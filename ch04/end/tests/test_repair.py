"""Repair hints: closest names, real types and real values."""

import json

from agent import run_agent
from models import FakeModel, ModelReply, ToolCall
from repair import SAME_QUERY, hint_for, uses_a_try
from trace_cases import H4_NO_ORDERS_YET

ANSWER = {"value": "North has 10 stores.", "number": 10, "unit": "stores",
          "sql": "SELECT 10", "rows_used": 1, "explanation": "Counted."}


def sql_call(sql):
    return ModelReply(None, [ToolCall("c1", "run_sql", {"sql": sql})])


def answer_call():
    return ModelReply(None, [ToolCall("c9", "final_answer", ANSWER)])


def test_missing_qualified_column(index):
    error = 'Binder Error: Table "o" does not have a column named "revenu"'
    hint = hint_for(error, "SELECT SUM(o.revenu) FROM orders o", index)
    assert hint == ("There is no column revenu. Closest real columns: "
                    "orders has revenue.")


def test_missing_table(index):
    error = "Catalog Error: Table with name order_line does not exist!"
    hint = hint_for(error, "SELECT * FROM order_line", index)
    assert hint.startswith("There is no table order_line. Closest real "
                           "tables: order_lines")


def test_type_error_shows_real_types(index):
    error = ("Binder Error: No function matches the given name and "
             "argument types 'sum(VARCHAR)'.")
    hint = hint_for(error, "SELECT SUM(status) FROM orders", index)
    assert hint == "Check the types. orders.status is VARCHAR."


def test_empty_result_shows_real_values_without_blame(index):
    sql = "SELECT COUNT(*) FROM stores s WHERE s.region = 'north'"
    hint = hint_for(None, sql, index)
    assert "'East', 'North', 'Online', 'South', 'West'" in hint
    assert "(you used 'north')" in hint
    assert "That may be correct." in hint
    assert "wrong" not in hint.lower()


def test_no_hint_when_there_is_nothing_useful(index):
    assert hint_for(None, "SELECT * FROM orders WHERE order_id = -1",
                    index) is None
    assert hint_for("Some other error", "SELECT 1", index) is None


def test_empty_result_with_real_values_points_at_joins(index):
    sql = ("SELECT COUNT(*) FROM orders o JOIN stores s "
           "ON o.store_id = s.store_id WHERE s.region = 'North' "
           "AND o.status = 'cancelled' "
           "AND o.order_date > DATE '2030-01-01'")
    hint = hint_for(None, sql, index)
    assert hint == (
        "The query found nothing. That may be correct. Its filters use "
        "real values (stores.region = 'North', orders.status = "
        "'cancelled'), so if you expected rows, check the joins and the "
        "date range.")
    assert "holds only" not in hint


def test_only_bad_values_get_the_value_list(index):
    sql = ("SELECT COUNT(*) FROM orders o JOIN stores s "
           "ON o.store_id = s.store_id WHERE s.region = 'North' "
           "AND o.status = 'Cancelled'")
    hint = hint_for(None, sql, index)
    assert "orders.status holds only 'cancelled', 'completed'" in hint
    assert "stores.region holds only" not in hint


def test_a_correct_empty_result_costs_no_try(index):
    # No completed orders yet this week: 0 is the right count.
    assert not uses_a_try(None, H4_NO_ORDERS_YET, index)
    assert "check the joins and the date range" in hint_for(
        None, H4_NO_ORDERS_YET, index)


def test_an_empty_result_with_a_bad_value_costs_a_try(index):
    sql = "SELECT COUNT(*) FROM stores WHERE region = 'north'"
    assert uses_a_try(None, sql, index)
    assert uses_a_try("Binder Error: anything", "SELECT 1", index)


def test_resending_a_blocked_query_gets_the_same_query_message(kora_db):
    blocked = "SELECT SUM(o.revenu) FROM orders o"
    model = FakeModel([sql_call(blocked), sql_call(blocked),
                       answer_call()])
    result = run_agent("How many stores are in the North region?",
                       model, kora_db)
    outputs = [json.loads(m["content"])
               for m in model.calls[-1]["messages"]
               if m["role"] == "tool"]
    assert outputs[0]["hint"].startswith("There is no column revenu.")
    assert outputs[1]["hint"] == SAME_QUERY
    assert SAME_QUERY == ("This is the same query as before. Change "
                          "it, or explain why it's right.")
    assert result.repairs == 2
