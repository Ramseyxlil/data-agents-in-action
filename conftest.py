"""Test setup for every chapter: each chapter imports its own code.

Every chapter's end/ folder has modules with the same names (agent.py,
models.py and so on), and chapter code imports them by plain name. So
before pytest imports a chapter's test file, that chapter's end/
folder has to come first on sys.path, and any same-named module from
another chapter has to be forgotten.

Doing this in each chapter's own conftest.py isn't enough: pytest
loads all of those at startup, so the last chapter loaded would win
for every chapter. This hook runs just before each test file is
imported, so the right chapter is in place every time.
"""

import re
import sys
from pathlib import Path

CHAPTER = re.compile(r"ch\d\d")


def chapter_end(path):
    """chNN/end for a test file in chNN/end/tests/, else None."""
    parts = Path(path).resolve().parts
    for i in range(len(parts) - 3):
        if (CHAPTER.fullmatch(parts[i]) and parts[i + 1] == "end"
                and parts[i + 2] == "tests"):
            return Path(*parts[:i + 2])
    return None


def is_chapter_end(folder):
    """True for any chNN/end folder."""
    folder = Path(folder)
    return (folder.name == "end"
            and CHAPTER.fullmatch(folder.parent.name) is not None)


def use_chapter(end):
    """Put one chapter's end/ first and forget other chapters' code."""
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        parent = Path(file).resolve().parent if file else None
        if parent and is_chapter_end(parent) and parent != end:
            del sys.modules[name]
    sys.path[:] = [p for p in sys.path if not is_chapter_end(p)]
    sys.path.insert(0, str(end))


def pytest_pycollect_makemodule(module_path, parent):
    """Switch chapters before pytest imports a chapter's test file."""
    end = chapter_end(module_path)
    if end is not None:
        use_chapter(end)
    # Returning None lets pytest build the module as it always does.
    return None
