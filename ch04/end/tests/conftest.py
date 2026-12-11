"""Shared setup for the guard tests: one Kora database and its index.

The conftest.py at the repo root puts ch04/end first on the path
before each test file here is imported, so other chapters'
same-named modules never get in the way. Nothing here reads .env.
"""

import sys
from pathlib import Path

import pytest

# trace_cases.py sits beside the tests. Importlib mode doesn't put
# this folder on the path, and no other chapter has a module of that
# name, so adding it here can't clash.
sys.path.append(str(Path(__file__).resolve().parent))


@pytest.fixture(scope="session")
def kora_db(tmp_path_factory):
    """The reader's Kora database, or a fresh build if there isn't one."""
    # Imported here so the path setup has run first.
    import kora
    from kora.config import resolve_db_path

    path = resolve_db_path()
    if not path.exists():
        path = tmp_path_factory.mktemp("kora") / "kora.duckdb"
        kora.build(path)
    return path


@pytest.fixture(scope="session")
def index(kora_db):
    """The schema index, built once for every test."""
    from schema_linking import build_index

    return build_index(kora_db)
