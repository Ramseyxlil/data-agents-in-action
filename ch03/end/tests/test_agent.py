"""The agent loop with local tools and MCP tools. No key needed."""

import json

import pytest
from agent import build_system_prompt, format_trace, run_agent
from connections import OnBehalfOfConnection, ServiceAccountConnection
from identity import exchange_on_behalf_of, sign_in
from mcp_tools import McpConnection
from models import FakeModel, ModelReply, ToolCall

REQUEST = {"measures": ["net_revenue"], "group_by": ["region"],
           "filters": [{"dimension": "fiscal_year", "op": "=",
                        "value": 2027},
                       {"dimension": "fiscal_quarter", "op": "=",
                        "value": 1}]}
ANSWER = {"value": "Done.", "number": 1, "unit": "USD",
          "sql": json.dumps(REQUEST), "rows_used": 1,
          "explanation": "Asked the semantic model."}


def script():
    """One semantic model query, then a final answer."""
    return FakeModel([
        ModelReply(None, [ToolCall("c1", "query_semantic_model",
                                   REQUEST)]),
        ModelReply(None, [ToolCall("c2", "final_answer", ANSWER)]),
    ])


def tool_output(model):
    """What the agent sent back to the model after the query."""
    message = model.calls[-1]["messages"][-1]
    assert message["role"] == "tool"
    return json.loads(message["content"])


def tomas_token(db):
    return exchange_on_behalf_of(sign_in("tomas", db))


@pytest.mark.parametrize("via", ["direct", "mcp"])
def test_loop_is_the_same_for_local_and_mcp_tools(kora_db, via):
    """Same script, same tool output, same answer, either way."""
    token = tomas_token(kora_db)
    if via == "mcp":
        connection = McpConnection(kora_db, token, require_token=True)
    else:
        connection = OnBehalfOfConnection(token, kora_db)
    model = script()
    with connection:
        result = run_agent("West last quarter?", model, connection)
    assert result.stopped_reason == "answered"
    assert tool_output(model)["rows"] == [["West", 1821493.76]]
    names = [tool["name"] for tool in model.calls[0]["tools"]]
    assert names == ["query_semantic_model", "final_answer"]
    steps = [step["step"] for step in result.trace]
    assert steps == ["model", "query", "result", "model"]
    assert result.trace[1]["ran_as"] == "tomas"


def test_prompt_lists_tools_and_the_persons_scope(kora_db):
    """The model is told whose data it reads. The rule is elsewhere."""
    connection = OnBehalfOfConnection(tomas_token(kora_db), kora_db)
    prompt = build_system_prompt(connection)
    assert "Today is Monday 2026-08-10." in prompt
    assert "query_semantic_model" in prompt
    assert "Tomas" in prompt and "West" in prompt
    assert "run_sql" not in prompt


def test_service_account_prompt_has_the_schema(kora_db):
    prompt = build_system_prompt(ServiceAccountConnection(kora_db))
    assert "run_sql" in prompt and "invoices(" in prompt


def test_tool_not_offered_is_not_run(kora_db):
    """On behalf of Tomas, a run_sql call goes nowhere."""
    connection = OnBehalfOfConnection(tomas_token(kora_db), kora_db)
    model = FakeModel([
        ModelReply(None, [ToolCall("c1", "run_sql",
                                   {"sql": "SELECT * FROM invoices"})]),
        ModelReply(None, [ToolCall("c2", "final_answer", ANSWER)]),
    ])
    result = run_agent("All invoices?", model, connection)
    assert model.calls[-1]["messages"][-1]["content"] == (
        "There is no tool called run_sql.")
    assert not [s for s in result.trace if s["step"] == "query"]


def test_trace_prints_who_each_query_ran_as(kora_db):
    connection = OnBehalfOfConnection(tomas_token(kora_db), kora_db)
    result = run_agent("West?", script(), connection)
    text = format_trace(result.trace)
    assert "query_semantic_model as tomas:" in text
    assert "params: [2027, 1, 'West']" in text
    assert "West | 1821493.76" in text
