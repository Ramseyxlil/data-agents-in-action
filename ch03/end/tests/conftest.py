"""Shared setup for chapter 3's tests: a signing key and a database.

Chapter code imports its neighbours by plain name (from semantic
import compile_query), the same way ask.py does. The conftest.py at
the repo root puts ch03/end first on the path before each test file
here is imported, so chapter 2's same-named modules never get in the
way. (The repo root, for kora, is added by pyproject.toml.)
"""

import pytest

# A made-up key for tests only. Tests never read your real .env.
TEST_SIGNING_KEY = "test-only-signing-key"


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    """Every test signs tokens with the same throwaway key."""
    monkeypatch.setenv("KORA_SIGNING_KEY", TEST_SIGNING_KEY)
    return TEST_SIGNING_KEY


@pytest.fixture(scope="session")
def kora_db(tmp_path_factory):
    """The reader's Kora database, or a fresh build if there isn't one."""
    # Imported here so the path setup above has run first.
    import kora
    from kora.config import resolve_db_path

    path = resolve_db_path()
    if not path.exists():
        path = tmp_path_factory.mktemp("kora") / "kora.duckdb"
        kora.build(path)
    return path
