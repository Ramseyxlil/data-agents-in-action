"""Service account versus on-behalf-of: who sees which regions."""

import pytest
from connections import (
    SERVICE_ACCOUNT,
    OnBehalfOfConnection,
    ServiceAccountConnection,
)
from identity import TokenError, exchange_on_behalf_of, sign_in

ALL_REGIONS = ["East", "North", "Online", "South", "West"]
BY_REGION = {"measures": ["net_revenue"], "group_by": ["region"]}


def data_token(person, db, **kwargs):
    return exchange_on_behalf_of(sign_in(person, db), **kwargs)


def regions_in(result):
    return [row[0] for row in result["rows"]]


def test_service_account_sees_every_region(kora_db):
    connection = ServiceAccountConnection(kora_db)
    assert connection.who == SERVICE_ACCOUNT
    assert connection.allowed_regions is None
    result = connection.run("query_semantic_model", BY_REGION, [])
    assert regions_in(result) == ALL_REGIONS


def test_service_account_offers_both_tools(kora_db):
    names = [t["name"] for t in ServiceAccountConnection(kora_db).tools()]
    assert names == ["run_sql", "query_semantic_model"]


@pytest.mark.parametrize("request_", [
    BY_REGION,
    {"measures": ["net_revenue"], "group_by": ["region"],
     "filters": [{"dimension": "region", "op": "=",
                  "value": "North"}]},
    {"measures": ["net_revenue"], "group_by": ["region"],
     "filters": [{"dimension": "region", "op": "in",
                  "value": ["North", "West", "East"]}]},
    {"measures": ["net_revenue", "target_revenue"],
     "group_by": ["region", "fiscal_year"]},
    {"measures": ["completed_order_revenue"],
     "group_by": ["region", "week_start"]},
])
def test_tomas_never_gets_north_rows(kora_db, request_):
    """Whatever the request says, the rule from the token wins."""
    connection = OnBehalfOfConnection(data_token("tomas", kora_db),
                                      kora_db)
    result = connection.run("query_semantic_model", request_, [])
    assert result["error"] is None
    assert set(regions_in(result)) <= {"West"}


def test_tomas_asking_for_north_total_gets_nothing(kora_db):
    connection = OnBehalfOfConnection(data_token("tomas", kora_db),
                                      kora_db)
    result = connection.run("query_semantic_model", {
        "measures": ["net_revenue"],
        "filters": [{"dimension": "region", "op": "=",
                     "value": "North"}]}, [])
    assert result["rows"] == [[None]]


def test_grace_sees_everything_on_her_own_behalf(kora_db):
    connection = OnBehalfOfConnection(data_token("grace", kora_db),
                                      kora_db)
    result = connection.run("query_semantic_model", BY_REGION, [])
    assert regions_in(result) == ALL_REGIONS


def test_on_behalf_of_offers_only_the_semantic_model(kora_db):
    """Raw SQL has no place to add the region rule, so it's not offered."""
    connection = OnBehalfOfConnection(data_token("grace", kora_db),
                                      kora_db)
    assert [t["name"] for t in connection.tools()] == [
        "query_semantic_model"]


@pytest.mark.parametrize("make_token, message", [
    (lambda db: None, "not a token"),
    (lambda db: "made.up.token", "bad signature"),
    (lambda db: sign_in("tomas", db), "wrong audience"),
    (lambda db: data_token("tomas", db, now=1_000_000), "expired"),
    (lambda db: data_token("tomas", db, scope="profile.read"),
     "missing scope"),
])
def test_bad_tokens_are_refused_before_any_query(kora_db, make_token,
                                                 message):
    with pytest.raises(TokenError, match=message):
        OnBehalfOfConnection(make_token(kora_db), kora_db)


def test_trace_records_who_each_query_ran_as(kora_db):
    trace = []
    connection = OnBehalfOfConnection(data_token("tomas", kora_db),
                                      kora_db)
    connection.run("query_semantic_model", BY_REGION, trace)
    ServiceAccountConnection(kora_db).run(
        "run_sql", {"sql": "SELECT 1"}, trace)
    queries = [step for step in trace if step["step"] == "query"]
    assert [q["ran_as"] for q in queries] == ["tomas", SERVICE_ACCOUNT]
    assert "IN (?)" in queries[0]["sql"]
    assert queries[0]["params"] == ["West"]
    # The token is never written into the trace.
    assert "eyJ" not in str(trace)
