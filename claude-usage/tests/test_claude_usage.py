"""Run: python3 -m unittest discover -s tests   (from the claude-usage folder)"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import claude_usage as cu  # noqa: E402

TZ = dt.datetime.now().astimezone().tzinfo


def ts(day, hour=10):
    return dt.datetime(2026, 12, day, hour, tzinfo=TZ).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def asst(sid, mid, day, model="claude-opus-5-5", out=100, entry="cli", cwd="/home/x/proj", cache_read=0):
    return {"type": "assistant", "sessionId": sid, "timestamp": ts(day), "entrypoint": entry, "cwd": cwd,
            "requestId": "r" + mid, "message": {"id": mid, "model": model,
            "usage": {"input_tokens": 10, "output_tokens": out, "cache_read_input_tokens": cache_read,
                      "cache_creation_input_tokens": 0}}}


def user(sid, text):
    return {"type": "user", "sessionId": sid, "message": {"role": "user", "content": text}}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.join(self.tmp.name, ".claude", "projects", "-home-x-proj")
        os.makedirs(os.path.join(root, "s1", "subagents"))
        self.root = os.path.join(self.tmp.name, ".claude")

        def write(path, rows):
            with open(path, "w") as fh:
                for r in rows:
                    fh.write(json.dumps(r) + "\n")

        # typed session: reply m1 written 3 times while streaming (output grows)
        write(os.path.join(root, "s1.jsonl"), [
            user("s1", "<command-name>/clear</command-name><command-message>clear</command-message>"),
            user("s1", "fix the login bug please"),
            asst("s1", "m1", 8, out=10), asst("s1", "m1", 8, out=50), asst("s1", "m1", 8, out=200),
            asst("s1", "m2", 9, out=100),
            {"type": "ai-title", "aiTitle": "Login bug fix", "sessionId": "s1"},
        ])
        # its subagent counts toward s1
        write(os.path.join(root, "s1", "subagents", "agent-a1.jsonl"), [
            user("s1", "search the code"), asst("s1", "m3", 9, model="claude-haiku-5-5", out=1000)])
        # a headless job
        write(os.path.join(root, "j1.jsonl"), [
            user("j1", "You are the nightly sweep. Go."), asst("j1", "m4", 10, model="claude-sonnet-5-5", out=500, entry="sdk-cli")])
        # an unnamed job
        write(os.path.join(root, "j2.jsonl"), [
            user("j2", "something else"), asst("j2", "m5", 10, out=50, entry="sdk-cli")])
        # last week
        write(os.path.join(root, "old.jsonl"), [user("old", "old work"), asst("old", "m6", 1, out=100)])
        # a private session
        write(os.path.join(root, "p1.jsonl"), [user("p1", "secret stuff"), asst("p1", "m7", 9, out=999)])
        self.priv = os.path.join(self.tmp.name, "private-sessions")
        os.makedirs(self.priv)
        open(os.path.join(self.priv, "p1.json"), "w").write("{}")
        self.rules = {"jobs": [{"name": "Nightly sweep", "prompt": "^You are the nightly sweep"}], "projects": []}
        self.start, self.end = cu.week_bounds("2026-W50")

    def tearDown(self):
        self.tmp.cleanup()

    def run_week(self, skip=frozenset()):
        msgs, sessions, fresh = cu.scan([(self.root, "test")], self.start - dt.timedelta(days=7), self.end, skip)
        cu.classify(sessions, self.rules)
        return cu.summarize(msgs, sessions, self.start, self.end), cu.summarize(msgs, sessions, self.start - dt.timedelta(days=7), self.start)

    def test_streaming_duplicates_counted_once_with_final_numbers(self):
        cur, _ = self.run_week(cu.skipped_ids([self.priv]))
        self.assertEqual(cur["totals"]["replies"], 5)          # m1..m5
        self.assertEqual(cur["totals"]["output"], 200 + 100 + 1000 + 500 + 50)

    def test_subagent_counts_toward_parent_and_title_wins(self):
        cur, _ = self.run_week(cu.skipped_ids([self.priv]))
        self.assertEqual(cur["totals"]["typed_sessions"], 1)
        self.assertEqual(cur["top_sessions"][0]["label"], "Login bug fix")

    def test_jobs_named_by_rules_and_unknown_share(self):
        cur, _ = self.run_week(cu.skipped_ids([self.priv]))
        names = {j["name"] for j in cur["by_job"]}
        self.assertIn("Nightly sweep", names)
        self.assertIn("Unknown job", names)
        self.assertEqual(cur["totals"]["job_runs"], 2)
        self.assertGreater(cur["unknown_job_share"], 0)

    def test_private_sessions_skipped(self):
        with_p, _ = self.run_week()
        without, _ = self.run_week(cu.skipped_ids([self.priv]))
        self.assertEqual(with_p["totals"]["output"] - without["totals"]["output"], 999)
        self.assertNotIn("secret", json.dumps(without))

    def test_last_week_split(self):
        cur, prev = self.run_week(cu.skipped_ids([self.priv]))
        self.assertEqual(prev["totals"]["replies"], 1)
        self.assertEqual(prev["week"], "2026-W49")

    def test_api_value(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000,
             "cache_creation_input_tokens": 1_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
        self.assertAlmostEqual(cu.api_value("claude-opus-5-5", u), 4 + 20 + 0.2 + 8)
        self.assertAlmostEqual(cu.api_value("claude-sonnet-4-5-20250929", {"output_tokens": 1_000_000}), 15)
        self.assertEqual(cu.api_value("<synthetic>", u), 0)

    def test_clean_prompt(self):
        self.assertEqual(cu._clean_prompt("<command-name>/clear</command-name>"), "")
        self.assertEqual(cu._clean_prompt("<command-name>/kiki-refresh</command-name><command-args>now</command-args>"), "/kiki-refresh now")
        self.assertEqual(cu._clean_prompt("  hello\n world "), "hello world")

    def test_meter_parse(self):
        m = cu.parse_meter("Current session: 40% used · resets Dec 8, 12:59am (America/Toronto)\n"
                           "Current week (all models): 22% used · resets Dec 12, 6:59pm (America/Toronto)")
        self.assertEqual(m["week"]["pct"], 22)
        self.assertEqual(m["session"]["pct"], 40)

    def test_html_renders(self):
        cur, prev = self.run_week(cu.skipped_ids([self.priv]))
        page = cu.render_html(cur, prev, {"week": {"pct": 22, "resets": "Fri"}, "at": "now"}, {}, "/x/refresh")
        self.assertIn("Reload", page)
        self.assertIn("22%", page)
        self.assertIn('"/x/refresh"', page)
        self.assertIn("Nightly sweep", page)

    def test_sources_parse(self):
        self.assertEqual(cu.parse_sources(["~/a/.claude:Mac"])[0][1], "Mac")
        self.assertEqual(cu.parse_sources(["C:\\Users\\me\\.claude"])[0][0], "C:\\Users\\me\\.claude")


if __name__ == "__main__":
    unittest.main()
