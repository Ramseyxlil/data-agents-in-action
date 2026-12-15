"""Check that every relative link in the repo's Markdown files works.

Links in the READMEs must never point to a file that was moved or
renamed. A reader who clicks one and lands on a 404 stops trusting
the rest of the guide, so CI runs this on every push.

    python scripts/check_links.py              every tracked .md file
    python scripts/check_links.py FILE.md ...  only these files
"""

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parent.parent

# [text](target) or ![alt](target), with an optional "title" after
# the target. The text may itself hold `code`.
LINK = re.compile(r"!?\[[^\]]*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
# A code span, like `[a](b)`, shows a link without being one.
CODE_SPAN = re.compile(r"`[^`]*`")
# Links to other sites, mail and anchors in the same page have no
# file in the repo to check.
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")
# Used only when git isn't there, as in a downloaded zip of the repo.
SKIP_DIRS = {".venv", "venv", ".git", "__pycache__", ".pytest_cache",
             ".ruff_cache", "data"}


def markdown_files(root):
    """Every .md file git tracks, or every .md file if git can't say."""
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.md"], cwd=root,
            capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        listed = ""
    if listed:
        return [root / name for name in listed.split("\0") if name]
    return [path for path in sorted(root.rglob("*.md"))
            if not SKIP_DIRS & set(path.relative_to(root).parts)]


def links_in(path):
    """(line number, target) for every link outside code."""
    in_fence = False
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, start=1):
        # Commands in fenced blocks are code, never links.
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # Swap each code span for a placeholder. A link whose text is
        # code, like [`checks.py`](end/checks.py), still matches, and
        # a link shown inside a code span no longer does.
        text = CODE_SPAN.sub("x", line)
        for match in LINK.finditer(text):
            yield number, match.group(1)


def broken_links(path):
    """'file:line: target' for every relative link with no file."""
    problems = []
    try:
        shown = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = path.as_posix()       # a file outside the repo
    for number, target in links_in(path):
        if target.startswith(SKIP_PREFIXES):
            continue
        # A link may point at a heading inside the file, after a #.
        file_part = unquote(target.split("#")[0].split("?")[0])
        if not (path.parent / file_part).exists():
            problems.append(f"{shown}:{number}: broken link {target}")
    return problems


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    paths = [Path(arg).resolve() for arg in args] or \
        markdown_files(REPO_ROOT)
    problems = []
    for path in paths:
        problems += broken_links(path)
    for problem in problems:
        print(problem)
    if problems:
        print(f"{len(problems)} broken link(s) found.")
        return 1
    print("All Markdown links point to real files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
