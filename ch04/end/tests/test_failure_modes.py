"""Checks for queries that run cleanly and give a wrong number."""

import json
from pathlib import Path

import pytest
from failure_modes import (
    conjuncts,
    constant_filters,
    fanout_check,
    grain_check,
    keyless_join_check,
    left_join_filter_check,
    parse,
    question_grain,
    reconcile,
)
from questions import NORTH_NET_FY2027_Q1, QUESTIONS
from sandbox import run
from sqlglot import exp
from trace_cases import (
    H2_KEYLESS_JOIN,
    H2_LOOKUP_BY_LAST_Q,
    H2_LOOKUP_BY_QUARTER,
    H4_LEFT_JOIN_FILTER,
)

RESULTS = Path(__file__).resolve().parents[1] / "results"

LAST_QUARTER = "What was North's revenue last quarter?"
WITH_RETURNS = NORTH_NET_FY2027_Q1.replace(
    "WHERE", "LEFT JOIN returns r ON r.order_id = o.order_id\nWHERE")


def test_fanout_flags_a_join_that_repeats_rows(kora_db):
    warnings = fanout_check(WITH_RETURNS, kora_db)
    assert len(warnings) == 1
    assert warnings[0].startswith(
        "Possible fan-out: returns has 47,145 rows but 44,373 distinct "
        "order_id")
    assert "SUM(i.revenue)" in warnings[0]


def test_fanout_inflates_the_number(kora_db):
    right = run(NORTH_NET_FY2027_Q1, kora_db)["rows"][0][0]
    inflated = run(WITH_RETURNS, kora_db)["rows"][0][0]
    assert right == 1586295.63
    assert round(inflated - right, 2) == 9711.90


def test_fanout_is_quiet_on_every_truth_query(kora_db):
    for question in QUESTIONS:
        assert fanout_check(question.truth_sql, kora_db) == []


def test_fanout_ignores_pre_aggregated_joins(kora_db):
    sql = """
        SELECT SUM(o.revenue) FROM orders o
        JOIN (SELECT order_id, SUM(refund_amount) AS refunds
              FROM returns GROUP BY order_id) r
          ON r.order_id = o.order_id
    """
    assert fanout_check(sql, kora_db) == []


def test_question_grain():
    assert question_grain("How did revenue change last week?") == "week"
    assert question_grain("Revenue by month?") == "month"
    assert question_grain(LAST_QUARTER) is None


def test_grain_flags_a_week_from_quarterly_totals(index):
    sql = ("SELECT net_revenue FROM finance_closed_totals "
           "WHERE region = 'North'")
    week = "How did North's revenue change last week?"
    warnings = grain_check(sql, week, index)
    assert warnings[0].startswith("Wrong grain: finance_closed_totals "
                                  "has one row per quarter")
    assert grain_check(sql, LAST_QUARTER, index) == []


def test_reconcile_matches_the_right_answer(kora_db):
    result = run(NORTH_NET_FY2027_Q1, kora_db)
    checked = reconcile(result, LAST_QUARTER, kora_db)
    assert checked["status"] == "match"


def test_reconcile_catches_a_clean_but_wrong_number(kora_db):
    sql = """
        SELECT SUM(o.revenue) FROM orders o
        JOIN stores s ON o.store_id = s.store_id
        JOIN fiscal_calendar c ON o.order_date = c.calendar_date
        WHERE s.region = 'North'
          AND c.fiscal_year = 2027 AND c.fiscal_quarter = 1
    """
    checked = reconcile(run(sql, kora_db), LAST_QUARTER, kora_db)
    assert checked["status"] == "mismatch"
    assert "1,586,295.63" in checked["message"]
    assert "1,701,710.66" in checked["message"]


def test_reconcile_sums_a_fiscal_year(kora_db):
    h3 = next(q for q in QUESTIONS if q.id == "h3")
    checked = reconcile(run(h3.truth_sql, kora_db), h3.question,
                        kora_db)
    assert checked["status"] == "match"


def test_reconcile_stays_quiet_without_a_trusted_total(kora_db):
    result = run("SELECT 123.45", kora_db)
    for question in ("What was North's revenue last week?",
                     "What was North's revenue in calendar 2025?",
                     "How did North do against target last quarter?",
                     "How many stores are in the North region?"):
        assert reconcile(result, question, kora_db)["status"] == \
            "no_total"


SELF_FANOUT = """
SELECT f.region, SUM(f.net_revenue) AS net_revenue,
       SUM(t.target_revenue) AS target_revenue
FROM finance_closed_totals f
JOIN stores s ON f.region = s.region
JOIN targets t ON t.store_id = s.store_id
 AND t.fiscal_year = f.fiscal_year AND t.fiscal_quarter = f.fiscal_quarter
WHERE f.region = 'North' AND f.fiscal_year = 2027
  AND f.fiscal_quarter = 1
GROUP BY f.region
"""

PER_QUARTER = """
SELECT SUM(t.target_revenue) AS target_revenue
FROM targets t
JOIN stores s ON t.store_id = s.store_id
JOIN finance_closed_totals f ON f.region = s.region
 AND f.fiscal_year = t.fiscal_year AND f.fiscal_quarter = t.fiscal_quarter
WHERE s.region = 'North' AND t.fiscal_year = 2027
  AND t.fiscal_quarter = 1
"""


def test_conjuncts_and_constant_filters():
    tree = parse("SELECT 1 FROM t a JOIN u b ON a.k = b.k AND b.x = 'y' "
                 "WHERE (a.r = 'North' AND a.y = 2027) OR a.z = 1")
    select = tree.find(exp.Select)
    where = select.args["where"].this
    assert len(conjuncts(where)) == 1          # the OR stays whole
    assert constant_filters(select) == {"b": {"x"}}


def test_join_keys_are_checked_together(kora_db):
    """finance_closed_totals is unique on year, quarter and region."""
    sql = """
        SELECT SUM(t.target_revenue)
        FROM targets t
        JOIN finance_closed_totals f
          ON f.fiscal_year = t.fiscal_year
         AND f.fiscal_quarter = t.fiscal_quarter
        WHERE f.region = 'North'
    """
    assert fanout_check(sql, kora_db) == []


def test_a_fanout_the_agent_wrote_itself_is_flagged(kora_db):
    warnings = fanout_check(SELF_FANOUT, kora_db)
    assert warnings == [
        "Possible fan-out: stores has 40 rows but 5 distinct region, so "
        "joining on it repeats finance_closed_totals rows and "
        "SUM(f.net_revenue) counts some of them more than once. "
        "Aggregate stores per region first, or drop the join."]


def test_the_self_fanout_inflates_tenfold(kora_db):
    """North has 10 stores, so each finance row is counted 10 times."""
    row = run(SELF_FANOUT, kora_db)["rows"][0]
    assert row == ["North", 15862956.3, 1635356.31]


def test_a_correct_per_quarter_join_stays_quiet(kora_db):
    assert fanout_check(PER_QUARTER, kora_db) == []
    assert run(PER_QUARTER, kora_db)["rows"] == [[1635356.31]]


def test_reconcile_ignores_target_columns(kora_db):
    """The total is net_revenue, not the target beside it."""
    checked = reconcile(run(SELF_FANOUT, kora_db), LAST_QUARTER,
                        kora_db)
    assert checked["status"] == "mismatch"
    assert "gives 15,862,956.30" in checked["message"]


def test_a_filter_in_a_left_join_on_clause_is_flagged():
    assert left_join_filter_check(H4_LEFT_JOIN_FILTER) == [
        "The condition s.region = 'North' is in the ON clause of a "
        "LEFT JOIN, so it doesn't remove any orders rows. Every row is "
        "still summed. Move it to WHERE, or use an inner JOIN."]


def test_the_same_filter_in_where_is_not_flagged():
    moved = H4_LEFT_JOIN_FILTER.replace(
        "AND s.region = 'North'\n", "\n").replace(
        "  GROUP BY", "  WHERE s.region = 'North'\n  GROUP BY")
    assert "WHERE s.region = 'North'" in moved
    assert left_join_filter_check(moved) == []


def test_an_inner_join_is_not_flagged():
    inner = H4_LEFT_JOIN_FILTER.replace("LEFT JOIN stores",
                                        "JOIN stores")
    assert left_join_filter_check(inner) == []


def test_nothing_aggregated_from_the_left_is_not_flagged():
    sql = ("SELECT o.order_id, s.region FROM orders o LEFT JOIN "
           "stores s ON o.store_id = s.store_id AND s.region = 'North'")
    assert left_join_filter_check(sql) == []


def test_the_left_join_filter_really_sums_every_region(kora_db):
    rows = run(H4_LEFT_JOIN_FILTER, kora_db)["rows"]
    assert rows[1] == ["2026-08-03", 616308.61]


def test_a_keyless_join_is_flagged_for_the_right_reason():
    # The left join check once fired three times here, about targets
    # rows. The target was right. The finance row was summed ten
    # times, once per North store.
    assert keyless_join_check(H2_KEYLESS_JOIN) == [
        "finance_closed_totals is joined to stores and targets with no "
        "key, only filters, so each of its rows is attached to every "
        "row they have. SUM(f.net_revenue) counts it once per row. Join "
        "it on a column they share, or total it in its own query or "
        "CTE."]
    assert left_join_filter_check(H2_KEYLESS_JOIN) == []


def test_the_keyless_join_really_sums_tenfold(kora_db):
    row = run(H2_KEYLESS_JOIN, kora_db)["rows"][0]
    assert row == [1635356.31, 15862956.3]


@pytest.mark.parametrize("sql", [H2_LOOKUP_BY_QUARTER,
                                 H2_LOOKUP_BY_LAST_Q])
def test_a_correct_lookup_by_constant_is_quiet(sql):
    # f.region = 'North' picks the finance row shown beside the
    # target, so neither check may speak.
    assert left_join_filter_check(sql) == []
    assert keyless_join_check(sql) == []


def test_a_filter_only_join_is_not_keyless():
    assert keyless_join_check(H4_LEFT_JOIN_FILTER) == []


def test_a_range_join_is_a_key():
    sql = ("SELECT SUM(o.revenue) FROM weeks wr LEFT JOIN orders o "
           "ON o.order_date BETWEEN wr.week_start AND wr.week_end")
    assert "BETWEEN wr.week_start AND wr.week_end" in H4_LEFT_JOIN_FILTER
    assert keyless_join_check(sql) == []


def test_one_row_ctes_side_by_side_are_not_keyless():
    h2 = next(q for q in QUESTIONS if q.id == "h2")
    assert "FROM actual, goal" in h2.truth_sql
    assert keyless_join_check(h2.truth_sql) == []


def saved_sql():
    """Every run_sql query in the saved scorecards."""
    found = []
    for path in sorted(RESULTS.glob("scorecard_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        records = data if isinstance(data, list) else data["records"]
        found += [step["sql"] for record in records
                  for step in record["trace"]
                  if step["step"] == "run_sql"
                  and isinstance(step.get("sql"), str)]
    return found


def test_keyless_join_fires_only_on_the_real_bug():
    saved = saved_sql()
    if not saved:
        pytest.skip("No saved scorecards in ch04/end/results/. They "
                    "stay out of git; run scorecard.py to make some.")
    truth = [sql for q in QUESTIONS
             for sql in [q.truth_sql] + [a.truth_sql
                                         for a in q.alternates]]
    flagged = {sql for sql in saved + truth if keyless_join_check(sql)}
    assert flagged == {H2_KEYLESS_JOIN}
