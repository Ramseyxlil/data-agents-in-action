"""The semantic model over MCP: a real server, started over stdio."""

import json

import pytest
from connections import SERVICE_ACCOUNT
from identity import exchange_on_behalf_of, sign_in
from mcp_server import query_semantic_model
from mcp_tools import McpConnection

BY_REGION = {"measures": ["net_revenue"], "group_by": ["region"],
             "filters": [{"dimension": "fiscal_year", "op": "=",
                          "value": 2027}]}
ALL_REGIONS = ["East", "North", "Online", "South", "West"]


def data_token(person, db):
    return exchange_on_behalf_of(sign_in(person, db))


def regions_in(result):
    return [row[0] for row in result["rows"]]


@pytest.fixture(scope="module")
def open_server(kora_db):
    """Start a fresh server, closed again when the module is done."""
    started = []

    def start(data_token=None, require_token=False):
        connection = McpConnection(kora_db, data_token, require_token)
        started.append(connection)
        return connection

    yield start
    for connection in started:
        connection.close()


def test_server_lists_the_semantic_model_tool(open_server):
    connection = open_server()
    assert [t["name"] for t in connection.tools()] == [
        "query_semantic_model"]


def test_token_is_not_in_the_schema_the_model_sees(kora_db, open_server):
    token = data_token("tomas", kora_db)
    connection = open_server(token, require_token=True)
    schema = json.dumps(connection.tools()).lower()
    assert "token" not in schema
    assert token.lower() not in schema
    assert set(connection.tools()[0]["parameters"]["properties"]) == {
        "measures", "group_by", "filters"}


def test_without_require_token_it_answers_as_service_account(
        kora_db, open_server):
    """The section 3.3 gap: Tomas's token is ignored."""
    connection = open_server(data_token("tomas", kora_db))
    trace = []
    result = connection.run("query_semantic_model", BY_REGION, trace)
    assert regions_in(result) == ALL_REGIONS
    assert trace[0]["ran_as"] == SERVICE_ACCOUNT


def test_with_require_token_a_call_without_one_is_refused(open_server):
    connection = open_server(None, require_token=True)
    trace = []
    result = connection.run("query_semantic_model", BY_REGION, trace)
    assert result["error"].startswith("Refused")
    assert result["rows"] == []
    assert trace[0]["ran_as"] == "refused"


def test_with_require_token_tomas_gets_west_only(kora_db, open_server):
    connection = open_server(data_token("tomas", kora_db),
                             require_token=True)
    trace = []
    result = connection.run("query_semantic_model", BY_REGION, trace)
    assert regions_in(result) == ["West"]
    assert trace[0]["ran_as"] == "tomas"
    assert trace[0]["params"][-1] == "West"


def test_server_refuses_a_forged_token(kora_db):
    """Checked in-process, the same function the server calls."""
    head, body, _ = data_token("tomas", kora_db).split(".")
    result, ran_as, _ = query_semantic_model(
        BY_REGION, f"{head}.{body}.forged", True, kora_db)
    assert ran_as is None
    assert "bad signature" in result["error"]
