"""The guarded agent, driven by a scripted FakeModel. No key needed."""

import json
from datetime import date

from agent import (
    SYSTEM_PROMPT_TEMPLATE,
    Guards,
    build_system_prompt,
    format_trace,
    run_agent,
)
from models import FakeModel, ModelReply, ToolCall
from tools import describe_schema, run_sql
from trace_cases import H4_NO_ORDERS_YET, H4_NO_REVENUE_YET

QUESTION = "How many stores are in the North region?"
GOOD_SQL = "SELECT COUNT(*) FROM stores WHERE region = 'North'"
ANSWER = {
    "value": "North has 10 stores.", "number": 10, "unit": "stores",
    "sql": GOOD_SQL, "rows_used": 1, "explanation": "Counted rows.",
}


def sql_call(sql, call_id="c1"):
    return ModelReply(None, [ToolCall(call_id, "run_sql", {"sql": sql})])


def answer_call(call_id="c9"):
    return ModelReply(None, [ToolCall(call_id, "final_answer", ANSWER)])


def tool_outputs(model):
    """Every tool message the agent sent back, parsed."""
    return [json.loads(m["content"]) for m in model.calls[-1]["messages"]
            if m["role"] == "tool"]


def steps(result):
    return [step["step"] for step in result.trace]


def test_guards_off_is_the_naive_agent(kora_db):
    """Same prompt, same tool output, same trace as before guards."""
    model = FakeModel([sql_call(GOOD_SQL), answer_call()])
    result = run_agent(QUESTION, model, kora_db, guards=Guards.off())
    today = date(2026, 8, 10)
    assert model.calls[0]["system"] == SYSTEM_PROMPT_TEMPLATE.format(
        weekday=today.strftime("%A"), today=today.isoformat(),
        schema=describe_schema(kora_db))
    assert steps(result) == ["model", "run_sql", "sql_result", "model"]
    assert tool_outputs(model) == [run_sql(GOOD_SQL, kora_db)]
    assert result.answer.number == 10


def test_guards_off_has_no_repair_limit(kora_db):
    bad = [sql_call(f"SELECT nope{i} FROM stores") for i in range(4)]
    model = FakeModel(bad + [answer_call()])
    result = run_agent(QUESTION, model, kora_db, guards=Guards.off())
    assert result.stopped_reason == "answered"
    assert "repair" not in steps(result)


def test_linking_shows_fewer_tables(kora_db):
    model = FakeModel([answer_call()])
    result = run_agent(QUESTION, model, kora_db)
    system = model.calls[0]["system"]
    assert "stores(store_id INTEGER" in system
    assert "region values: 'East', 'North'" in system
    assert "warehouses(" not in system
    assert result.trace[0]["step"] == "linking"
    assert "stores" in result.trace[0]["tables"]


def test_prompt_stays_naive_about_business_meaning():
    prompt = build_system_prompt(None, schema="t(a INTEGER)")
    for word in ("fiscal", "invoice", "net revenue", "May"):
        assert word not in prompt


def test_checks_block_before_running(kora_db):
    model = FakeModel([sql_call("DROP TABLE orders"),
                       sql_call(GOOD_SQL), answer_call()])
    result = run_agent(QUESTION, model, kora_db)
    assert result.blocked == 1
    assert "blocked" in steps(result)
    first = tool_outputs(model)[0]
    assert first["error"].startswith("DROP is not allowed")


def test_repair_sends_a_hint_and_records_the_new_sql(kora_db):
    model = FakeModel([sql_call("SELECT COUNT(*) FROM stores s "
                                "WHERE s.regin = 'North'"),
                       sql_call(GOOD_SQL), answer_call()])
    result = run_agent(QUESTION, model, kora_db)
    assert result.stopped_reason == "answered"
    assert result.repairs == 1
    repair = next(s for s in result.trace if s["step"] == "repair")
    assert repair["try"] == 1
    assert "regin" in repair["error"]
    assert repair["hint"].endswith("stores has region.")
    assert repair["new_sql"] == GOOD_SQL
    assert tool_outputs(model)[0]["hint"] == repair["hint"]


def test_empty_result_gets_a_value_hint(kora_db):
    model = FakeModel([sql_call("SELECT COUNT(*) FROM stores "
                                "WHERE region = 'north'"),
                       sql_call(GOOD_SQL), answer_call()])
    result = run_agent(QUESTION, model, kora_db)
    hint = tool_outputs(model)[0]["hint"]
    assert "stores.region holds only" in hint
    assert result.repairs == 1


def test_repair_limit_stops_the_agent(kora_db):
    bad = [sql_call(f"SELECT nope{i} FROM stores") for i in range(3)]
    model = FakeModel(bad + [answer_call()])
    result = run_agent(QUESTION, model, kora_db,
                       guards=Guards(max_repairs=2))
    assert result.stopped_reason == "repair_limit"
    assert result.answer is None
    assert result.repairs == 2
    assert steps(result)[-1] == "repair_limit"


def test_no_repair_means_no_hints_and_no_limit(kora_db):
    bad = [sql_call(f"SELECT nope{i} FROM stores") for i in range(3)]
    model = FakeModel(bad + [answer_call()])
    result = run_agent(QUESTION, model, kora_db,
                       guards=Guards(repair=False))
    assert result.stopped_reason == "answered"
    assert all("hint" not in out for out in tool_outputs(model))


def test_failure_checks_warn_the_model(kora_db):
    sql = ("SELECT net_revenue FROM finance_closed_totals "
           "WHERE region = 'North' LIMIT 1")
    model = FakeModel([sql_call(sql), answer_call()])
    run_agent("How did North's revenue change last week?", model,
              kora_db)
    warnings = tool_outputs(model)[0]["warnings"]
    assert warnings[0].startswith("Wrong grain")


def test_semantic_tool_can_be_offered(kora_db):
    model = FakeModel([answer_call()])
    run_agent(QUESTION, model, kora_db, tools="both")
    names = [tool["name"] for tool in model.calls[0]["tools"]]
    assert names == ["run_sql", "query_semantic_model", "final_answer"]
    model = FakeModel([answer_call()])
    run_agent(QUESTION, model, kora_db, tools="semantic")
    names = [tool["name"] for tool in model.calls[0]["tools"]]
    assert names == ["query_semantic_model", "final_answer"]


def test_trace_prints_linking_and_repairs(kora_db):
    model = FakeModel([sql_call("SELECT nope FROM stores"),
                       sql_call(GOOD_SQL), answer_call()])
    text = format_trace(run_agent(QUESTION, model, kora_db).trace)
    assert "[linking] tables shown to the model:" in text
    assert "    stores: matches 'store' (table name)" in text
    assert "-> blocked by the checks, not run" in text
    assert "[repair try 1] hint:" in text


def test_a_true_empty_result_costs_no_repair_try(kora_db):
    # From an h4 run: no completed orders yet this week, so 0 and
    # NULL are right. They once used up every try and ended the run
    # with repair_limit. With one try allowed, the second empty
    # result would have stopped it.
    model = FakeModel([sql_call(H4_NO_ORDERS_YET),
                       sql_call(H4_NO_REVENUE_YET), answer_call()])
    result = run_agent("How did North's revenue change last week?",
                       model, kora_db, guards=Guards(max_repairs=1))
    assert result.stopped_reason == "answered"
    assert result.repairs == 0
    assert steps(result).count("hint") == 2
    hints = [out["hint"] for out in tool_outputs(model)]
    assert all("check the joins and the date range" in h for h in hints)
