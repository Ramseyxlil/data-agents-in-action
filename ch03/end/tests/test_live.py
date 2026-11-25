"""One real question per provider, on behalf of Tomas, over MCP.

Run with:  pytest -m live ch03/end/tests/test_live.py
Each test skips unless its key and model are set in .env.
"""

import os

import pytest
from agent import run_agent
from connections import make_cache, open_connection
from dotenv import load_dotenv
from models import make_model
from scoring import matches, regions_net

from kora.config import REPO_ROOT, resolve_db_path

load_dotenv(REPO_ROOT / ".env")
DB_PATH = resolve_db_path()


@pytest.mark.live
@pytest.mark.parametrize("provider, key, model_name", [
    ("openai", "OPENAI_API_KEY", "OPENAI_MODEL"),
    ("anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"),
])
def test_live_on_behalf_of_over_mcp(provider, key, model_name):
    """Tomas asks about West, and gets West's number, as Tomas."""
    if not (os.getenv(key) and os.getenv(model_name)):
        pytest.skip(f"{key} and {model_name} are not set")
    if not DB_PATH.exists():
        pytest.skip("Build Kora first: python scripts/setup_kora.py")
    with open_connection("obo", "mcp", DB_PATH, "tomas",
                         make_cache(False)) as connection:
        result = run_agent("What was West's revenue last quarter?",
                           make_model(provider), connection)
    assert result.stopped_reason == "answered", result.error
    expected = regions_net(["West"], DB_PATH)
    assert matches("money", expected, result.answer.number)
    ran_as = {s["ran_as"] for s in result.trace if s["step"] == "query"}
    assert ran_as == {"tomas"}
