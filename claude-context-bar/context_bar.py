#!/usr/bin/env python3
"""Claude Code status line, on one row: a context bar, the folder the
session started in, and its git branch.

Claude Code pipes session JSON to this script and shows what it prints.
Standard library only. No network, no tokens.

  python3 context_bar.py --install     copy to ~/.claude and turn it on
  python3 context_bar.py --uninstall   turn it off
  python3 context_bar.py --demo        show what it looks like
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

WARN_AT, HIGH_AT = 60, 80  # percent: green below 60, orange from 60, red from 80
# 256-colour codes that stay readable on light and dark terminals
GREEN, ORANGE, RED, GREY = 34, 166, 160, 244
INSTALLED_NAME = "context_bar.py"
FOLDER = "📁 "
BRANCH = "🌿 "
BRANCH_MAX = 30


def paint(text: str, code: int) -> str:
    return f"\033[38;5;{code}m{text}\033[0m"


def clean(text: str) -> str:
    """Drop control characters, so an odd folder name cannot move the cursor."""
    return "".join(c for c in text if c.isprintable())


def tokens(n: float) -> str:
    if n >= 999_500:
        return f"{n / 1_000_000:.1f}M"
    return f"{n / 1000:.0f}k" if n >= 1000 else str(int(n))


def short_path(path: str, room: int) -> str:
    """~ for home; if still too long, cut the middle and keep both ends."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        path = "~" + path[len(home):]
    path = clean(path)
    if len(path) <= room:
        return path
    keep = max(room - 1, 8)
    head = keep // 3
    return path[:head] + "…" + path[-(keep - head):]


def width(text: str) -> int:
    """Columns on screen: colour codes take none, the icons take two."""
    return len(re.sub(r"\033\[[0-9;]*m", "", text)) + text.count("📁") + text.count("🌿")


def git_branch(folder: str) -> str:
    """Branch name, a short commit id if no branch is checked out, or "" outside git."""
    for args in (["symbolic-ref", "--short", "-q", "HEAD"], ["rev-parse", "--short", "-q", "HEAD"]):
        try:
            r = subprocess.run(["git", "-C", folder, *args], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        name = clean(r.stdout.strip())
        if r.returncode == 0 and name:
            return name if len(name) <= BRANCH_MAX else name[:BRANCH_MAX - 1] + "…"
    return ""


def context_part(ctx: dict, bar: int, with_tokens: bool) -> str:
    pct = ctx.get("used_percentage")
    if pct is None:  # no reply yet in this session
        return "Context " + paint("░" * bar, GREY) + " new"
    shown = max(0, min(100, pct))
    filled = round(shown * bar / 100)
    if shown > 0:
        filled = max(filled, 1)
    colour = RED if shown >= HIGH_AT else ORANGE if shown >= WARN_AT else GREEN
    line = (
        "Context "
        + paint("█" * filled, colour)
        + paint("░" * (bar - filled), GREY)
        + " "
        + paint(f"{shown:.0f}% used", colour)
    )
    used = ctx.get("total_input_tokens")
    return line + (f" ({tokens(used)} tokens)" if used and with_tokens else "")


def render(data: dict, columns: int) -> str:
    """One line. Short of room: drop the token count, then shorten the bar,
    then drop "now in", and only then cut the middle of the path."""
    room = max(columns - 4, 20)  # Claude Code needs 4 columns of spacing
    ctx = data.get("context_window") or {}
    ws = data.get("workspace") or {}
    now = ws.get("current_dir") or data.get("cwd") or ""
    start = ws.get("project_dir") or now
    left_parts = [context_part(ctx, 20, True), context_part(ctx, 20, False), context_part(ctx, 10, False)]
    if not start:
        return left_parts[0]
    branch = git_branch(start)
    branch = f"  {BRANCH}{branch}" if branch else ""
    folders = [short_path(start, 10_000) + branch]
    if now and now != start:
        inside = now.startswith(start.rstrip(os.sep) + os.sep)
        moved = clean(os.path.relpath(now, start)) if inside else short_path(now, 10_000)
        folders.insert(0, f"{folders[0]} (now in {moved})")
    for folder in folders:
        for left in left_parts:
            line = f"{left}  {FOLDER}{folder}"
            if width(line) <= room:
                return line
    left = f"{left_parts[-1]}  {FOLDER}"
    path_room = room - width(left) - width(branch)
    if path_room < 12:  # very narrow: the folder matters more than the branch
        path_room, branch = room - width(left), ""
    return left + short_path(start, path_room) + branch


def claude_dir() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def read_settings(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_settings(path: str, data: dict) -> None:
    """Back up, then swap the file in one step."""
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".settings-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if os.path.exists(path):
        shutil.copy2(path, f"{path}.bak-context-bar-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def is_ours(status: dict | None) -> bool:
    return INSTALLED_NAME in (status or {}).get("command", "")


def install(force: bool) -> int:
    folder = claude_dir()
    os.makedirs(folder, exist_ok=True)
    settings = os.path.join(folder, "settings.json")
    data = read_settings(settings)
    old = data.get("statusLine")
    if old and not is_ours(old) and not force:
        print(f"You already have a status line: {old}\nNothing changed. Add --force to replace it.")
        return 1
    target = os.path.join(folder, INSTALLED_NAME)
    if os.path.realpath(__file__) != os.path.realpath(target):
        shutil.copyfile(__file__, target)
    if os.name == "nt":  # Claude Code may run this through Git Bash: forward slashes, quoted
        command = " ".join('"' + p.replace("\\", "/") + '"' for p in (sys.executable, target))
    else:
        command = f"{shlex.quote(sys.executable)} {shlex.quote(target)}"
    want = {"type": "command", "command": command}
    if old != want:
        data["statusLine"] = want
        write_settings(settings, data)
    print(f"On. Script: {target}\nSetting: statusLine in {settings}")
    return 0


def uninstall() -> int:
    settings = os.path.join(claude_dir(), "settings.json")
    data = read_settings(settings)
    if not is_ours(data.get("statusLine")):
        print("Not installed. Nothing changed.")
        return 0
    del data["statusLine"]
    write_settings(settings, data)
    print(f"Off. Removed statusLine from {settings}")
    return 0


def demo() -> int:
    here = os.getcwd()
    for pct, used in ((None, 0), (12, 24_000), (67, 134_000), (91, 182_000)):
        ctx = {"used_percentage": pct, "total_input_tokens": used}
        print(render({"workspace": {"project_dir": here}, "context_window": ctx}, 120))
    return 0


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if "--install" in argv:
        return install("--force" in argv)
    if "--uninstall" in argv:
        return uninstall()
    if "--demo" in argv:
        return demo()
    if argv or sys.stdin.isatty():
        print(__doc__)
        return 0 if not argv or argv[0] in ("-h", "--help") else 2
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError:
        print("Context bar: could not read the session data")
        return 0
    columns = os.environ.get("COLUMNS", "")
    print(render(data, int(columns) if columns.isdigit() else 80))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
