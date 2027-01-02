# claude-context-bar

Three things on one line at the bottom of the Claude Code terminal:

1. **Context bar:** how full the session's memory is.
2. **Folder:** where this Claude session was started.
3. **Branch:** the git branch of that folder. Hidden if the folder is not in a git repo.

```
Context ████████░░░░░░░░░░░░ 42% used (84k tokens)  📁 ~/src/my-project  🌿 main
```

If Claude moves to another folder during the session, the line adds `(now in ...)`.
In a narrow window it drops the token count first, then shortens the bar. The path is cut last.

## Turn it on

```
python3 context_bar.py --install
```

It copies the script to `~/.claude`, backs up `settings.json`, and adds one setting
(`statusLine`). It will not replace a status line you already have unless you add `--force`.

- **Turn it off:** `python3 context_bar.py --uninstall`
- **See it first:** `python3 context_bar.py --demo`
- **After an update:** run `--install` again to copy the new version.

## Colours

| Colour | Used | Meaning |
|---|---|---|
| Green | under 60% | Plenty of room |
| Orange | 60 to 79% | Finish the current task, then `/compact` or `/clear` |
| Red | 80% and up | Nearly full |

With auto-compact on, 100% is the point where Claude Code compacts by itself
(Claude Code 2.1.336 and later). Before that version, 100% is the model's full window.

## Good to know

- One Python file, standard library only. No network, no tokens.
- The line updates after each reply, so a branch you switch yourself shows after the next one.
- The bar is empty until the first one.
- It is a status line and not a plugin, because Claude Code reads the status line
  from `settings.json`.

Tests: `python3 -m unittest discover -s claude-context-bar/tests`
