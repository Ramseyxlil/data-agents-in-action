"""Runs the Markdown link check as part of the normal test suite."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_links.py"


def run_check(*args):
    # Use the same Python that runs pytest, so it works inside any
    # virtual environment without guessing the interpreter name.
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )


def test_every_link_in_the_repo_works():
    """A reader who clicks a README link must land on a real file."""
    result = run_check()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All Markdown links point to real files." in result.stdout


def test_a_broken_link_is_caught(tmp_path):
    """The check must fail, and say where, when a file has moved."""
    (tmp_path / "real.py").write_text("", encoding="utf-8")
    page = tmp_path / "README.md"
    page.write_text(
        "# Test\n"
        "\n"
        "This one works: [`real.py`](real.py).\n"
        "This one doesn't: [`gone.py`](end/gone.py).\n"
        "\n"
        "```bash\n"
        "[`also-gone.py`](also-gone.py) is code, so it is skipped.\n"
        "```\n",
        encoding="utf-8",
    )
    result = run_check(str(page))
    assert result.returncode == 1
    assert "README.md:4: broken link end/gone.py" in result.stdout
    assert "real.py" not in result.stdout
    assert "also-gone.py" not in result.stdout
