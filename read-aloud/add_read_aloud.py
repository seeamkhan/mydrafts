#!/usr/bin/env python3
"""Add the READ button to HTML files you already have.

    python3 add_read_aloud.py page.html          # one page
    python3 add_read_aloud.py site/              # every .html under a folder
    python3 add_read_aloud.py --inline page.html # script goes inside the page

By default it copies read-aloud.js next to the page (or to the top of the
folder) and adds one <script> tag. With --inline the page stays a single file,
good for a page you email or open from disk. Running it twice changes nothing.
Standard library only.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "read-aloud.js"
MARK = "data-read-aloud-script"


def add_tag(html: str, tag: str) -> str:
    """Put the tag before the last </body>, or at the end. Unchanged if already there."""
    if MARK in html or "read-aloud.js" in html:
        return html
    i = html.lower().rfind("</body>")
    return html + "\n" + tag + "\n" if i < 0 else html[:i] + tag + "\n" + html[i:]


def inline_tag() -> str:
    # "</script" inside the code would close the tag early
    code = SCRIPT.read_text(encoding="utf-8").replace("</script", "<\\/script")
    return f"<script {MARK}>\n{code}</script>"


def run(target: Path, inline: bool = False) -> int:
    """Returns how many pages changed."""
    pages = sorted(target.rglob("*.html")) if target.is_dir() else [target]
    base = target if target.is_dir() else target.parent
    changed = 0
    for page in pages:
        if page.is_symlink():
            continue
        html = page.read_bytes().decode("utf-8")
        src = os.path.relpath(base / "read-aloud.js", page.parent).replace(os.sep, "/")
        out = add_tag(html, inline_tag() if inline else f'<script {MARK} src="{src}" defer></script>')
        if out != html:
            page.write_bytes(out.encode("utf-8"))
            changed += 1
    if changed and not inline and (base / "read-aloud.js").resolve() != SCRIPT:
        shutil.copy2(SCRIPT, base / "read-aloud.js")
    return changed


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Add a READ button to HTML pages.")
    p.add_argument("target", type=Path, help="an .html file or a folder")
    p.add_argument("--inline", action="store_true", help="put the script inside each page")
    a = p.parse_args(argv)
    if not a.target.exists():
        print(f"not found: {a.target}", file=sys.stderr)
        return 1
    print(f"READ button added to {run(a.target, a.inline)} page(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
