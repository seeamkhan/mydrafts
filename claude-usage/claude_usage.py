#!/usr/bin/env python3
"""claude_usage.py - where did my Claude Code usage go this week?

One file, Python 3.9+, standard library only, no network, no install.
It reads Claude Code's own session logs (~/.claude/projects/**/*.jsonl) and
builds a visual weekly page: typed sessions vs background jobs, per job,
per project, per model, top sessions, this week vs last week.

It never calls a model. The optional `meter` command runs `claude -p "/usage"`,
which is a local command in Claude Code and uses no tokens.

Usage:
  claude_usage.py report [--week this|last|2026-W50] [--source DIR[:label] ...]
                         [--rules rules.json] [--meter meter.json|live]
                         [--out week.html] [--json] [--refresh-url URL]
  claude_usage.py meter [--save meter.json]

"API value" = tokens x public API price (table below, dated). It is a common
unit for comparing jobs, not a bill. On a subscription the real limit is the
week % from /usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

PRICES_AS_OF = "2026-11-03"
# model key -> (input, output, cache read) in USD per million tokens.
# Cache write: 1.25x input (5 minute) and 2x input (1 hour).
PRICES = {
    "fable-5-2": (8.0, 40.0, 0.20),
    "fable-5-1": (10.0, 50.0, 1.00),
    "fable-5": (10.0, 50.0, 1.00),
    "mythos-5-2": (8.0, 40.0, 0.20),
    "opus-5-5": (4.0, 20.0, 0.20),
    "opus-5": (5.0, 25.0, 0.50),
    "opus-4-8": (5.0, 25.0, 0.50),
    "opus-4-7": (5.0, 25.0, 0.50),
    "opus-4-6": (5.0, 25.0, 0.50),
    "opus-4-5": (5.0, 25.0, 0.50),
    "opus-4-1": (15.0, 75.0, 1.50),
    "opus-4": (15.0, 75.0, 1.50),
    "sonnet-5-5": (2.0, 10.0, 0.10),
    "sonnet-5": (2.0, 10.0, 0.20),
    "sonnet-4-6": (3.0, 15.0, 0.30),
    "sonnet-4-5": (3.0, 15.0, 0.30),
    "sonnet-4": (3.0, 15.0, 0.30),
    "haiku-5-5": (0.10, 0.50, 0.01),
    "haiku-4-5": (1.0, 5.0, 0.10),
}
FAMILY_FALLBACK = {"fable": "fable-5-2", "mythos": "mythos-5-2", "opus": "opus-5-5",
                   "sonnet": "sonnet-5-5", "haiku": "haiku-5-5"}
NOT_ON_DISK = "claude.ai chat, the phone app and cloud Claude Code sessions are not on this computer, so they are not counted here."


# ---------------------------------------------------------------- pricing

def model_key(model: str) -> str | None:
    if not model or model.startswith("<"):
        return None
    m = model.lower().replace("claude-", "")
    m = re.sub(r"-\d{8}$", "", m)          # drop date suffix
    m = re.sub(r"\[.*\]$", "", m)          # drop [1m] style tags
    if m in PRICES:
        return m
    for fam, key in FAMILY_FALLBACK.items():
        if fam in m:
            return key
    return None


def family(model: str) -> str:
    k = model_key(model) or "other"
    for fam in ("fable", "mythos", "opus", "sonnet", "haiku"):
        if k.startswith(fam):
            return fam.capitalize() + " " + k[len(fam) + 1:].replace("-", ".")
    return "Other"


def api_value(model: str, u: dict) -> float:
    k = model_key(model)
    if not k:
        return 0.0
    pin, pout, pread = PRICES[k]
    cc = u.get("cache_creation") or {}
    w1h = cc.get("ephemeral_1h_input_tokens", 0) or 0
    w5m = cc.get("ephemeral_5m_input_tokens")
    if w5m is None:
        w5m = max((u.get("cache_creation_input_tokens", 0) or 0) - w1h, 0)
    usd = ((u.get("input_tokens", 0) or 0) * pin
           + (u.get("output_tokens", 0) or 0) * pout
           + w5m * pin * 1.25 + w1h * pin * 2.0
           + (u.get("cache_read_input_tokens", 0) or 0) * pread)
    return usd / 1_000_000


# ---------------------------------------------------------------- weeks

def week_bounds(spec: str, now: dt.datetime | None = None):
    """Return (start, end) local datetimes, Monday 00:00 to next Monday 00:00."""
    now = now or dt.datetime.now().astimezone()
    if spec in ("this", "last"):
        monday = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        if spec == "last":
            monday -= dt.timedelta(days=7)
    else:
        mt = re.fullmatch(r"(\d{4})-W(\d{1,2})", spec)
        if not mt:
            raise SystemExit(f"bad --week {spec!r}; use this, last or 2026-W50")
        d = dt.date.fromisocalendar(int(mt.group(1)), int(mt.group(2)), 1)
        monday = dt.datetime(d.year, d.month, d.day).astimezone()
    return monday, monday + dt.timedelta(days=7)


def parse_ts(s: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------- scanning

def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    return ""


def _clean_prompt(t: str) -> str:
    """Return the words worth showing for a first prompt, or '' to skip it."""
    t = t.strip()
    if (not t or t.startswith("<local-command-caveat>") or t.startswith("<system-reminder>")
            or t.startswith("<local-command-stdout>") or t.startswith("Caveat:")
            or t.startswith("[Request interrupted")):
        return ""
    m = re.match(r"<command-name>(/[\w:-]+)</command-name>", t)
    if m:   # a slash command: /clear says nothing, others are a fair label
        if m.group(1) in ("/clear", "/compact", "/resume", "/model", "/usage", "/config", "/exit"):
            return ""
        args = re.search(r"<command-args>(.*?)</command-args>", t, re.S)
        t = (m.group(1) + " " + (args.group(1) if args else "")).strip()
    return re.sub(r"\s+", " ", t).strip()


def skipped_ids(dirs) -> set:
    """Session ids to leave out: every <id>.json in the given folders
    (for example ~/.claude/private-sessions, so private sessions never show)."""
    out = set()
    for d in dirs or []:
        for f in glob.glob(os.path.join(os.path.expanduser(d), "*.json")):
            out.add(os.path.splitext(os.path.basename(f))[0])
    return out


def scan(sources, since: dt.datetime, until: dt.datetime, skip=frozenset()):
    """Read every session file that may hold messages in [since, until).

    Returns (messages, sessions, freshness).
    messages: one dict per unique API reply (streaming duplicates merged).
    sessions: key -> {first_prompt, title, cwd, entrypoints, source}.
    """
    msgs: dict = {}
    sessions: dict = {}
    fresh = {}
    cutoff = since.timestamp()
    for root, label in sources:
        files = glob.glob(os.path.join(root, "projects", "**", "*.jsonl"), recursive=True)
        newest = 0.0
        for f in files:
            try:
                mt = os.path.getmtime(f)
            except OSError:
                continue
            newest = max(newest, mt)
            if mt < cutoff:            # a file cannot hold entries newer than its mtime
                continue
            parts = f.replace("\\", "/").split("/")
            parent = parts[-3] if "subagents" in parts[-2:] else None
            sid_guess = parent or os.path.splitext(parts[-1])[0]
            if sid_guess in skip:
                continue
            _scan_file(f, label, parent, since, until, msgs, sessions, skip)
        fresh[label] = {"path": root, "files": len(files),
                        "newest": dt.datetime.fromtimestamp(newest).astimezone().isoformat(timespec="minutes") if newest else None}
    return list(msgs.values()), sessions, fresh


def _scan_file(path, label, parent, since, until, msgs, sessions, skip=frozenset()):
    sid_file = os.path.splitext(os.path.basename(path))[0]
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return
    with fh:
        for line in fh:
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            sid = parent or d.get("sessionId") or sid_file
            if sid in skip:
                continue
            skey = f"{label}:{sid}"
            if t == "ai-title" and not parent:
                sessions.setdefault(skey, {})["title"] = d.get("aiTitle")
                continue
            if t == "user" and not parent and not d.get("isMeta"):
                s = sessions.setdefault(skey, {})
                if not s.get("first_prompt"):
                    txt = _clean_prompt(_text((d.get("message") or {}).get("content")))
                    if txt:
                        s["first_prompt"] = txt[:300]
                continue
            if t != "assistant":
                continue
            m = d.get("message") or {}
            u = m.get("usage")
            if not u or not m.get("model") or m["model"].startswith("<"):
                continue
            ts = parse_ts(d.get("timestamp", ""))
            if not ts or not (since <= ts < until):
                continue
            s = sessions.setdefault(skey, {})
            s.setdefault("cwd", d.get("cwd", ""))
            s.setdefault("source", label)
            s.setdefault("entrypoints", set()).add(d.get("entrypoint") or "")
            s.setdefault("start", ts)
            key = m.get("id") or f"{d.get('requestId')}:{d.get('uuid')}"
            rec = msgs.get(key)
            if rec is None:
                msgs[key] = {"ts": ts, "model": m["model"], "usage": dict(u), "session": skey,
                             "subagent": bool(parent), "source": label}
            else:   # streaming writes the same reply several times; keep the largest numbers
                for k2, v in u.items():
                    if isinstance(v, (int, float)) and v > (rec["usage"].get(k2) or 0):
                        rec["usage"][k2] = v
                if u.get("cache_creation"):
                    rec["usage"]["cache_creation"] = u["cache_creation"]


# ---------------------------------------------------------------- naming

def load_rules(path):
    if not path:
        return {"jobs": [], "projects": []}
    with open(path, encoding="utf-8") as fh:
        r = json.load(fh)
    r.setdefault("jobs", [])
    r.setdefault("projects", [])
    return r


def _match(rule, fields) -> bool:
    keys = [k for k in ("prompt", "cwd", "model", "entrypoint", "source", "title") if k in rule]
    if not keys:
        return False
    return all(re.search(rule[k], fields.get(k) or "", re.I | re.S) for k in keys)


def classify(sessions, rules):
    for s in sessions.values():
        eps = s.get("entrypoints") or set()
        s["kind"] = "job" if eps and all(e.startswith("sdk") for e in eps) else "typed"
        fields = {"prompt": s.get("first_prompt", ""), "cwd": s.get("cwd", ""), "source": s.get("source", ""),
                  "entrypoint": ",".join(sorted(eps)), "title": s.get("title", ""), "model": ""}
        s["job"] = None
        if s["kind"] == "job":
            s["job"] = next((r["name"] for r in rules["jobs"] if _match(r, fields)), "Unknown job")
        proj = next((r["name"] for r in rules["projects"] if _match(r, fields)), None)
        if not proj:
            cwd = (s.get("cwd") or "").replace("\\", "/").rstrip("/")
            if re.search(r"^(/private)?/(var/folders|tmp)/", cwd) or "/Temp/" in cwd:
                proj = "temp folder"
            else:
                proj = cwd.rsplit("/", 1)[-1] or "unknown"
        s["project"] = proj
        s["label"] = (s.get("title") or s.get("first_prompt") or "(no prompt)")[:80]


# ---------------------------------------------------------------- summary

def summarize(msgs, sessions, start, end):
    days = [(start + dt.timedelta(days=i)).date() for i in range(7)]
    tot = {"api_value": 0.0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0, "replies": 0}
    by_day = {d.isoformat(): {"typed": 0.0, "job": 0.0} for d in days}
    by_job, by_proj, by_model, by_sess, by_src = {}, {}, {}, {}, {}
    used_sessions = set()
    for r in msgs:
        if not (start <= r["ts"] < end):
            continue
        u = r["usage"]
        v = api_value(r["model"], u)
        s = sessions.get(r["session"], {})
        kind = s.get("kind", "typed")
        tot["api_value"] += v
        tot["input"] += u.get("input_tokens", 0) or 0
        tot["output"] += u.get("output_tokens", 0) or 0
        tot["cache_write"] += u.get("cache_creation_input_tokens", 0) or 0
        tot["cache_read"] += u.get("cache_read_input_tokens", 0) or 0
        tot["replies"] += 1
        day = r["ts"].date().isoformat()
        if day in by_day:
            by_day[day][kind] += v
        name = s.get("job") if kind == "job" else "Typed sessions"
        by_job[name] = by_job.get(name, 0.0) + v
        by_proj[s.get("project", "unknown")] = by_proj.get(s.get("project", "unknown"), 0.0) + v
        fam = family(r["model"])
        by_model[fam] = by_model.get(fam, 0.0) + v
        by_sess[r["session"]] = by_sess.get(r["session"], 0.0) + v
        by_src[r["source"]] = by_src.get(r["source"], 0.0) + v
        used_sessions.add(r["session"])
    typed = [k for k in used_sessions if sessions.get(k, {}).get("kind") == "typed"]
    jobs = [k for k in used_sessions if sessions.get(k, {}).get("kind") == "job"]
    job_value = sum(v for k, v in by_job.items() if k != "Typed sessions")
    top = sorted(by_sess.items(), key=lambda kv: -kv[1])[:5]

    def ranked(d):
        return [{"name": k, "api_value": round(v, 4)} for k, v in sorted(d.items(), key=lambda kv: -kv[1])]

    return {
        "week": f"{start.isocalendar()[0]}-W{start.isocalendar()[1]:02d}",
        "start": start.date().isoformat(), "end": (end - dt.timedelta(days=1)).date().isoformat(),
        "totals": {**tot, "api_value": round(tot["api_value"], 4),
                   "typed_sessions": len(typed), "job_runs": len(jobs)},
        "unknown_job_share": round((by_job.get("Unknown job", 0.0) / job_value) if job_value else 0.0, 4),
        "by_day": [{"day": d, "typed": round(v["typed"], 4), "job": round(v["job"], 4)} for d, v in by_day.items()],
        "by_job": ranked(by_job), "by_project": ranked(by_proj), "by_model": ranked(by_model), "by_source": ranked(by_src),
        "top_sessions": [{"label": sessions.get(k, {}).get("label", k), "kind": sessions.get(k, {}).get("kind"),
                          "job": sessions.get(k, {}).get("job"), "project": sessions.get(k, {}).get("project"),
                          "source": sessions.get(k, {}).get("source"), "api_value": round(v, 4)} for k, v in top],
    }


def summarize_until(msgs, sessions, start, end, cutoff):
    """Like summarize(start, end) but only counting replies before cutoff."""
    return summarize([r for r in msgs if r["ts"] < cutoff], sessions, start, end)


# ---------------------------------------------------------------- meter

METER_RE = {
    "session": re.compile(r"Current session:\s*(\d+)% used\s*[·-]\s*resets\s*(.+)"),
    "week": re.compile(r"Current week \(all models\):\s*(\d+)% used\s*[·-]\s*resets\s*(.+)"),
}


def parse_meter(text: str) -> dict:
    out = {}
    for k, rx in METER_RE.items():
        m = rx.search(text)
        if m:
            out[k] = {"pct": int(m.group(1)), "resets": m.group(2).strip()}
    return out


def run_meter() -> dict:
    exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    try:
        p = subprocess.run([exe, "-p", "/usage", "--model", "haiku"], capture_output=True,
                           text=True, timeout=90, cwd=tempfile.gettempdir())
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "why": str(e)}
    m = parse_meter(p.stdout + p.stderr)
    m["ok"] = bool(m.get("week"))
    m["at"] = dt.datetime.now().astimezone().isoformat(timespec="minutes")
    return m


# ---------------------------------------------------------------- html

CSS = """
:root{--bg:#fbfaf7;--card:#fff;--ink:#1d1d1b;--mute:#6b6a65;--line:#e6e3dc;--typed:#3b6fd8;--job:#e0803a;--bar:#3b6fd8;--up:#c0392b;--down:#2e8b57}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--card:#201f1d;--ink:#eceae4;--mute:#a19f98;--line:#33322e;--typed:#6f9cf5;--job:#f0a066;--bar:#6f9cf5;--up:#ff7b6b;--down:#5fcf8f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:980px;margin:0 auto;padding:20px 16px 40px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:12px;justify-content:space-between}
h1{font-size:22px;margin:0}h2{font-size:15px;margin:0 0 10px;color:var(--mute);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.meta{color:var(--mute);font-size:13px}
button{font:inherit;padding:8px 16px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
button:hover{border-color:var(--typed)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:18px 0}
.tile,.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.big{font-size:30px;font-weight:700;line-height:1.1}.sub{color:var(--mute);font-size:13px}
.up{color:var(--up)}.down{color:var(--down)}
.grid{display:grid;align-items:start;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin-top:12px}
.meter{height:10px;background:var(--line);border-radius:5px;overflow:hidden;margin-top:8px}.meter i{display:block;height:100%;background:var(--typed)}
svg text{fill:var(--ink);font-size:12px}svg .m{fill:var(--mute)}
table{width:100%;border-collapse:collapse;font-size:14px}td{padding:6px 4px;border-top:1px solid var(--line);vertical-align:top}td.n{text-align:right;white-space:nowrap}
.tag{font-size:11px;padding:1px 6px;border-radius:9px;background:var(--line);color:var(--mute);margin-left:4px}
.legend span{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 10px;vertical-align:-1px}
.hb{margin:0 0 8px}.hl{font-size:13px;margin-bottom:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ht{display:flex;align-items:center;gap:6px}.ht i{display:block;height:12px;border-radius:3px}.ht span{color:var(--mute);font-size:12px;white-space:nowrap}
footer{margin-top:18px;color:var(--mute);font-size:12px}
"""


def _money(v):
    return f"${v:,.2f}" if v < 100 else f"${v:,.0f}"


def _delta(cur, prev):
    if not prev:
        return '<span class="sub">no data last week</span>'
    ch = (cur - prev) / prev * 100
    cls, arrow = ("up", "&#9650;") if ch > 0 else ("down", "&#9660;")
    return f'<span class="{cls}">{arrow} {abs(ch):.0f}%</span> <span class="sub">vs same point last week</span>'


def _hbars(items, color="var(--bar)", limit=8):
    """Horizontal bars as plain HTML, so labels stay readable on a phone."""
    items = [i for i in items if i["api_value"] > 0][:limit]
    if not items:
        return '<p class="sub">Nothing this week.</p>'
    mx = max(i["api_value"] for i in items)
    rows = []
    for i in items:
        pct = max(1.5, 100 * i["api_value"] / mx)
        rows.append(f'<div class="hb"><div class="hl">{html.escape(i["name"])}</div>'
                    f'<div class="ht"><i style="width:{pct:.1f}%;background:{color}"></i>'
                    f'<span>{_money(i["api_value"])}</span></div></div>')
    return "".join(rows)


def _daybars(by_day):
    w, h, pad = 600, 200, 28
    mx = max([d["typed"] + d["job"] for d in by_day] + [0.0001])
    bw = (w - pad) / 7
    out = [f'<svg viewBox="0 0 {w} {h + 22}" width="100%" role="img">']
    for n, d in enumerate(by_day):
        x = pad + n * bw + bw * 0.18
        th = (h - 20) * d["typed"] / mx
        jh = (h - 20) * d["job"] / mx
        out.append(f'<rect x="{x:.1f}" y="{h - th:.1f}" width="{bw * 0.64:.1f}" height="{th:.1f}" fill="var(--typed)" rx="2"/>')
        out.append(f'<rect x="{x:.1f}" y="{h - th - jh:.1f}" width="{bw * 0.64:.1f}" height="{jh:.1f}" fill="var(--job)" rx="2"/>')
        tot = d["typed"] + d["job"]
        if tot > 0:
            out.append(f'<text class="m" x="{x + bw * 0.32:.1f}" y="{h - th - jh - 4:.1f}" text-anchor="middle">{_money(tot)}</text>')
        day = dt.date.fromisoformat(d["day"])
        out.append(f'<text x="{x + bw * 0.32:.1f}" y="{h + 16}" text-anchor="middle">{day.strftime("%a %d")}</text>')
    out.append("</svg>")
    return "".join(out)


def render_html(cur, prev, meter, fresh, refresh_url=None, title="Claude usage"):
    t, p = cur["totals"], (prev or {}).get("totals", {})
    now = dt.datetime.now().astimezone().strftime("%a %b %d, %I:%M %p")
    tiles = []
    if meter and meter.get("week"):
        wk = meter["week"]
        tiles.append(f'<div class="tile"><div class="sub">Plan used this week</div><div class="big">{wk["pct"]}%</div>'
                     f'<div class="meter"><i style="width:{min(wk["pct"], 100)}%"></i></div>'
                     f'<div class="sub">resets {html.escape(wk["resets"])}</div></div>')
    if meter and meter.get("session"):
        se = meter["session"]
        tiles.append(f'<div class="tile"><div class="sub">Current 5-hour window</div><div class="big">{se["pct"]}%</div>'
                     f'<div class="meter"><i style="width:{min(se["pct"], 100)}%"></i></div>'
                     f'<div class="sub">resets {html.escape(se["resets"])}</div></div>')
    tiles.append(f'<div class="tile"><div class="sub">API value (estimate)</div><div class="big">{_money(t["api_value"])}</div>'
                 f'<div>{_delta(t["api_value"], p.get("api_value"))}</div></div>')
    tiles.append(f'<div class="tile"><div class="sub">Typed sessions</div><div class="big">{t["typed_sessions"]}</div>'
                 f'<div>{_delta(t["typed_sessions"], p.get("typed_sessions"))}</div></div>')
    tiles.append(f'<div class="tile"><div class="sub">Background job runs</div><div class="big">{t["job_runs"]}</div>'
                 f'<div>{_delta(t["job_runs"], p.get("job_runs"))}</div></div>')
    rows = "".join(
        f'<tr><td>{html.escape(s["label"])}<span class="tag">{html.escape(s["job"] or "typed")}</span>'
        f'<span class="tag">{html.escape(s["source"] or "")}</span></td><td class="n">{_money(s["api_value"])}</td></tr>'
        for s in cur["top_sessions"]) or '<tr><td class="sub">Nothing this week.</td></tr>'
    src = " &middot; ".join(f'{html.escape(k)}: newest file {html.escape(v["newest"] or "none")}' for k, v in fresh.items())
    js_url = json.dumps(refresh_url) if refresh_url else "null"
    meter_note = f' Plan meter read {html.escape(meter["at"])}.' if meter and meter.get("at") else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)} {cur['week']}</title>
<style>{CSS}</style></head><body><main>
<header><div><h1>{html.escape(title)}: week of {dt.date.fromisoformat(cur['start']).strftime('%b %d')}</h1>
<div class="meta">Updated {now}.{meter_note}</div></div>
<button id="reload" type="button">Reload</button></header>
<div class="tiles">{''.join(tiles)}</div>
<div class="card"><h2>Each day</h2><div class="legend sub"><span style="background:var(--typed)"></span>typed sessions<span style="background:var(--job)"></span>background jobs</div>{_daybars(cur['by_day'])}</div>
<div class="grid">
<div class="card"><h2>Background jobs</h2>{_hbars([j for j in cur['by_job'] if j['name'] != 'Typed sessions'], 'var(--job)', 12)}</div>
<div class="card"><h2>By project</h2>{_hbars(cur['by_project'])}</div>
<div class="card"><h2>By model</h2>{_hbars(cur['by_model'])}</div>
<div class="card"><h2>By computer</h2>{_hbars(cur['by_source'])}</div>
<div class="card"><h2>Top 5 sessions</h2><table>{rows}</table></div>
</div>
<footer>API value = tokens x public API price ({PRICES_AS_OF}); a way to compare, not a bill. {NOT_ON_DISK}<br>
Unknown job share: {cur['unknown_job_share'] * 100:.0f}% of job usage. Sources: {src}</footer>
</main><script>
document.getElementById('reload').onclick=async function(){{var u={js_url};this.disabled=true;this.textContent='Reloading...';
try{{if(u){{var r=await fetch(u,{{method:'POST',credentials:'same-origin'}});
if(!r.ok&&r.status!==404&&r.status!==405)throw new Error(r.status);}}location.reload();}}
catch(e){{this.textContent='Reload failed ('+e.message+')';this.disabled=false;}}}};
</script></body></html>"""


# ---------------------------------------------------------------- cli

def parse_sources(vals):
    out = []
    for v in vals or [os.path.expanduser("~/.claude")]:
        path, label = v, None
        m = re.match(r"^(.*?):([A-Za-z][\w .-]*)$", v)
        if m and not re.match(r"^[A-Za-z]$", m.group(1)):   # keep C:\ paths intact
            path, label = m.group(1), m.group(2)
        path = os.path.expanduser(path)
        out.append((path, label or os.path.basename(os.path.dirname(path.rstrip("/\\"))) or "local"))
    return out


def write_atomic(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def cmd_report(a):
    start, end = week_bounds(a.week)
    pstart = start - dt.timedelta(days=7)
    sources = parse_sources(a.source)
    rules = load_rules(a.rules)
    msgs, sessions, fresh = scan(sources, pstart, end, skipped_ids(a.skip_sessions))
    classify(sessions, rules)
    cur = summarize(msgs, sessions, start, end)
    # A week in progress is compared with last week up to the same point,
    # not with a whole week (Monday morning would always look like -90%).
    now = dt.datetime.now().astimezone()
    prev = summarize(msgs, sessions, pstart, start)
    if start <= now < end:
        prev = summarize_until(msgs, sessions, pstart, start, pstart + (now - start))
    meter = None
    if a.meter == "live":
        meter = run_meter()
    elif a.meter and os.path.exists(a.meter):
        with open(a.meter, encoding="utf-8") as fh:
            meter = json.load(fh)
    if a.json:
        cur["last_week_totals"] = prev["totals"]
        cur["meter"] = meter
        cur["sources"] = fresh
        print(json.dumps(cur, indent=2, default=str))
    if a.out:
        write_atomic(a.out, render_html(cur, prev, meter, fresh, a.refresh_url, a.title))
        if not a.json:
            print(a.out)


def cmd_meter(a):
    m = run_meter()
    if a.save:
        write_atomic(a.save, json.dumps(m, indent=2))
    print(json.dumps(m, indent=2))
    return 0 if m.get("ok") else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="build the weekly page or JSON")
    r.add_argument("--week", default="this")
    r.add_argument("--source", action="append", help="a .claude folder, optionally :label (repeatable)")
    r.add_argument("--rules", help="JSON file that names jobs and projects")
    r.add_argument("--meter", help="meter JSON saved by `meter --save`, or 'live'")
    r.add_argument("--out", help="write the HTML page here")
    r.add_argument("--json", action="store_true", help="print the numbers as JSON")
    r.add_argument("--refresh-url", help="Reload button POSTs here before reloading the page")
    r.add_argument("--title", default="Claude usage")
    r.add_argument("--skip-sessions", action="append",
                   help="folder of <session-id>.json files to leave out, e.g. private sessions (repeatable)")
    m = sub.add_parser("meter", help="read the plan meter with claude -p /usage (no tokens)")
    m.add_argument("--save")
    a = ap.parse_args(argv)
    if a.cmd == "report":
        if not a.out and not a.json:
            a.json = True
        return cmd_report(a)
    return cmd_meter(a)


if __name__ == "__main__":
    sys.exit(main() or 0)
