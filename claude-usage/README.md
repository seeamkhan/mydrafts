# claude-usage

Where did my Claude Code usage go this week? One Python file reads Claude Code's own
session logs and makes a visual weekly page: typed sessions vs background jobs, per job,
per project, per model, per computer, top 5 sessions, this week vs last week, and the
plan meter from `/usage`.

- One file, Python 3.9+, standard library only. No install, no network.
- Never calls a model. `meter` runs `claude -p "/usage"`, a local command that uses no tokens.

## Use it anywhere (work laptop too)

```
python3 claude_usage.py report --out week.html
```

Open `week.html`. That reads `~/.claude` on this computer for this week.

## Options

```
claude_usage.py report --week this|last|2026-W50
                       --source ~/.claude:Laptop --source /backup/mac/.claude:Mac
                       --rules rules.json          # name your headless jobs
                       --meter meter.json | live   # plan meter (week %, reset time)
                       --skip-sessions ~/.claude/private-sessions
                       --out week.html --json --refresh-url URL
claude_usage.py meter --save meter.json
```

- **Background jobs** are sessions started with `claude -p` (entrypoint `sdk-*`). Name
  them in a rules file (see `rules.example.json`): match on the first prompt, the folder,
  or the title. Tip: start each job from a folder named after it.
- **API value** = tokens x public API price (dated table in the file). A way to compare
  jobs, not a bill. On a subscription the real limit is the week % from `/usage`.
- **Not counted:** claude.ai chat, the phone app, cloud Claude Code sessions (they are
  not on disk).
- **Reload button:** reloads the page. With `--refresh-url` it first POSTs there, so a
  small server can rebuild the page on demand.

## Notes

- Streaming writes the same reply several times; each reply is counted once.
- Subagent logs count toward the session that started them.
- Before using it at work, check that reading Claude Code's own local logs with a
  local script is allowed there. Work data stays on the work computer.

## Tests

```
python3 -m unittest discover -s tests
```
