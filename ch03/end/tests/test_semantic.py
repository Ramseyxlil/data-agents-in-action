"""The semantic model: one definition per measure, and the access rule."""

import json

import pytest
from semantic import SemanticError, compile_query, load_model
from sources import SemanticModelSource

from kora.config import REPO_ROOT

NUMBERS = json.loads((REPO_ROOT / "ch01" / "numbers.json")
                     .read_text(encoding="utf-8"))


def eq(dimension, value):
    return {"dimension": dimension, "op": "=", "value": value}


NORTH_Q1 = [eq("region", "North"), eq("fiscal_year", 2027),
            eq("fiscal_quarter", 1)]


def ask(db, request, allowed_regions=None):
    """Run one request and return the result dict."""
    result, _, _ = SemanticModelSource(db, allowed_regions).call(request)
    assert result["error"] is None, result["error"]
    return result


def test_net_revenue_matches_finance(kora_db):
    """North's last quarter, exactly as numbers.json has it."""
    result = ask(kora_db, {"measures": ["net_revenue"],
                           "filters": NORTH_Q1})
    assert result["rows"] == [[NUMBERS["north_fy2027q1_net"]]]


def test_fy2024_net_revenue_matches(kora_db):
    """The invoices column, the one finance means."""
    result = ask(kora_db, {"measures": ["net_revenue"],
                           "filters": [eq("region", "North"),
                                       eq("fiscal_year", 2024)]})
    assert result["rows"] == [[NUMBERS["north_fy2024_invoices_revenue"]]]


def test_target_matches(kora_db):
    """Net revenue and target side by side, each counted once."""
    result = ask(kora_db, {"measures": ["net_revenue", "target_revenue"],
                           "filters": NORTH_Q1})
    assert result["columns"] == ["net_revenue", "target_revenue"]
    assert result["rows"] == [[NUMBERS["north_fy2027q1_net"],
                               NUMBERS["north_fy2027q1_target"]]]


def test_weekly_figures_match(kora_db):
    """Completed orders, Monday to Sunday, as numbers.json counts."""
    result = ask(kora_db, {
        "measures": ["completed_order_revenue"],
        "group_by": ["week_start"],
        "filters": [eq("region", "North"),
                    {"dimension": "week_start", "op": ">=",
                     "value": "2026-07-27"}]})
    assert result["rows"] == [
        ["2026-07-27", NUMBERS["north_week_prev"]],
        ["2026-08-03", NUMBERS["north_week_last"]]]


def test_grouped_by_region_and_quarter(kora_db):
    """Two measures from two facts, lined up on the shared dimensions."""
    result = ask(kora_db, {
        "measures": ["net_revenue", "target_revenue"],
        "group_by": ["region", "fiscal_quarter"],
        "filters": [eq("fiscal_year", 2027)]})
    north = [row for row in result["rows"] if row[:2] == ["North", 1]]
    assert north == [["North", 1, NUMBERS["north_fy2027q1_net"],
                      NUMBERS["north_fy2027q1_target"]]]


@pytest.mark.parametrize("request_, message", [
    ({"measures": ["revenue"]}, "Unknown measure 'revenue'"),
    ({"measures": []}, "at least one measure"),
    ({"measures": ["net_revenue"], "group_by": ["warehouse"]},
     "Unknown dimension 'warehouse'"),
    ({"measures": ["target_revenue"], "group_by": ["week_start"]},
     "target_revenue can't be broken down"),
    ({"measures": ["net_revenue"],
      "filters": [eq("fiscal_year", "last year")]},
     "not a valid integer"),
    ({"measures": ["net_revenue"],
      "filters": [{"dimension": "region", "op": "LIKE",
                   "value": "N%"}]}, "Unknown op"),
    ("SELECT 1", "must be a JSON object"),
])
def test_bad_requests_are_rejected_clearly(request_, message):
    """The message goes back to the model, so it must say what's wrong."""
    with pytest.raises(SemanticError, match=message):
        compile_query(load_model(), request_, None)


def test_bad_requests_come_back_as_data(kora_db):
    """The tool never raises. The model reads the error and retries."""
    result, sql, _ = SemanticModelSource(kora_db).call(
        {"measures": ["profit"]})
    assert "Unknown measure" in result["error"]
    assert sql is None and result["rows"] == []


def test_values_are_bound_parameters(kora_db):
    """Model input never becomes SQL text."""
    sneaky = "North' OR '1'='1"
    sql, params = compile_query(load_model(), {
        "measures": ["net_revenue"],
        "filters": [eq("region", sneaky)]}, {"North"})
    assert sneaky not in sql and "North" not in sql
    assert params == [sneaky, "North"]
    result = ask(kora_db, {"measures": ["net_revenue"],
                           "filters": [eq("region", sneaky)]})
    assert result["rows"] == [[None]]


def test_allowed_regions_wins_over_the_request(kora_db):
    """Tomas sees West only, whatever filter the model asks for."""
    west = {"West"}
    ungrouped = ask(kora_db, {"measures": ["net_revenue"],
                              "filters": NORTH_Q1}, west)
    assert ungrouped["rows"] == [[None]]
    grouped = ask(kora_db, {"measures": ["net_revenue"],
                            "group_by": ["region"],
                            "filters": NORTH_Q1}, west)
    assert grouped["rows"] == []
    everything = ask(kora_db, {"measures": ["net_revenue"],
                               "group_by": ["region"]}, west)
    assert [row[0] for row in everything["rows"]] == ["West"]


def test_no_regions_means_no_rows(kora_db):
    """An empty scope returns nothing, rather than everything."""
    result = ask(kora_db, {"measures": ["net_revenue"],
                           "group_by": ["region"]}, set())
    assert result["rows"] == []
