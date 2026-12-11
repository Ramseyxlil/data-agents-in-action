"""The break_queries cases: self-made fan-outs, quiet joins, and the
queries the model really wrote in a scorecard run."""

import pytest
import trace_cases
from break_queries import (
    ALIAS_REUSED,
    CASES,
    KEYLESS_JOIN,
    LEFT_JOIN_FILTER,
    MISSING_PERIOD,
    TWO_MAXIMUMS,
    run_case,
)
from checks import check_query
from sandbox import run

BY_ID = {case["id"]: case for case in CASES}


def words(sql):
    """SQL with comments dropped and whitespace squashed."""
    lines = [line for line in sql.splitlines()
             if not line.lstrip().startswith("--")]
    return " ".join(" ".join(lines).split())


@pytest.mark.parametrize("ours, theirs", [
    (LEFT_JOIN_FILTER, trace_cases.H4_LEFT_JOIN_FILTER),
    (KEYLESS_JOIN, trace_cases.H2_KEYLESS_JOIN),
    (TWO_MAXIMUMS, trace_cases.H1_TWO_MAXIMUMS),
    (MISSING_PERIOD, trace_cases.H1_MISSING_PERIOD),
    # Only change: IN for =, which DuckDB needs to run it.
    (ALIAS_REUSED, trace_cases.H2_ALIAS_REUSED.replace(") = (",
                                                       ") IN (")),
])
def test_cases_are_the_sql_the_model_wrote(ours, theirs):
    assert words(ours) == words(theirs)


def test_self_made_fanout_is_caught_and_wrong(kora_db, index):
    record = run_case(dict(BY_ID["f5"]), kora_db, index)
    assert record["verdict"] == "WRONG"
    assert record["value"] == 15862956.3
    assert record["right"] == [{"kind": "money", "value": 1586295.63}]
    warnings = record["failure_checks"]["warnings"]
    assert warnings[0].startswith("Possible fan-out: stores has 40 rows")
    assert "failure checks" in record["caught_by"]


def test_per_quarter_join_is_right_and_not_flagged(kora_db, index):
    record = run_case(dict(BY_ID["p1"]), kora_db, index)
    assert record["verdict"] == "right"
    assert record["value"] == 1635356.31
    assert record["failure_checks"]["status"] == "silent"
    assert record["caught_by"] == []


def test_an_alias_reused_in_a_cte_passes_and_is_right(kora_db, index):
    assert check_query(ALIAS_REUSED, index) == []
    record = run_case(dict(BY_ID["p2"]), kora_db, index)
    assert record["checks"]["status"] == "passed"
    assert record["verdict"] == "right"
    assert record["value"] == 1586295.63
    assert record["caught_by"] == []
    row = run(ALIAS_REUSED, kora_db)["rows"][0]
    assert row[3:5] == [1586295.63, 1635356.31]


def test_a_left_join_filter_is_warned_and_wrong(kora_db, index):
    record = run_case(dict(BY_ID["f6"]), kora_db, index)
    assert record["value"] == 616308.61
    assert [r["value"] for r in record["right"]] == [115282.97,
                                                     112600.72]
    assert record["verdict"] == "WRONG"
    warnings = record["failure_checks"]["warnings"]
    assert len(warnings) == 1
    assert warnings[0].startswith(
        "The condition s.region = 'North' is in the ON clause")


def test_two_maximums_are_reported_honestly(kora_db, index):
    record = run_case(dict(BY_ID["n3"]), kora_db, index)
    assert record["value"] == 4
    assert record["right"] == [{"kind": "count", "value": 1.0}]
    assert record["verdict"] == "WRONG"
    # Nothing catches it. The next query's hint only says where to
    # look.
    assert record["caught_by"] == []
    assert "check the joins and the date range" in \
        record["followup_hint"]


def test_a_keyless_join_is_warned_for_the_right_reason(kora_db, index):
    record = run_case(dict(BY_ID["f7"]), kora_db, index)
    assert record["value"] == 15862956.3
    assert record["right"] == [{"kind": "money", "value": 1586295.63}]
    assert record["verdict"] == "WRONG"
    after = record["failure_checks"]
    assert after["status"] == "warned"
    assert after["reconcile"] == "no_total"
    assert len(after["warnings"]) == 1
    assert after["warnings"][0].startswith(
        "finance_closed_totals is joined to stores and targets with no "
        "key")
    row = run(KEYLESS_JOIN, kora_db)["rows"][0]
    assert row[0] == 1635356.31


@pytest.mark.parametrize("case_id", ["p1", "p2"])
def test_right_answers_stay_silent(case_id, kora_db, index):
    record = run_case(dict(BY_ID[case_id]), kora_db, index)
    assert record["failure_checks"]["status"] == "silent"
