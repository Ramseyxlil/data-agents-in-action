"""The scorecard's guard measures, judged on recorded traces."""

import json

from break_queries import ALIAS_REUSED
from checks import explain
from questions import QUESTIONS, accepted_answers
from scorecard import measure_guards, rescore
from trace_cases import (
    H2_ALIAS_REUSED,
    H2_RIGHT_IN_TEXT,
    H2_RIGHT_IN_TEXT_NUMBER,
    H4_AMBIGUOUS,
)

H2 = next(q for q in QUESTIONS if q.id == "h2")
# What the old checker said about the h2 queries.
OLD_MESSAGE = ("Table targets has no column region. Its columns are: "
               "target_id, store_id, fiscal_year, fiscal_quarter, "
               "target_revenue.")


def blocked(sql, problem):
    return [{"step": "run_sql", "sql": sql},
            {"step": "blocked", "problems": [problem]}]


def record_for(trace, answer=None, verdict="NO_ANSWER", accepted=()):
    return {"id": "h2", "guards": "on", "run": 1, "level": "hard",
            "question": H2.question, "answer": answer, "trace": trace,
            "verdict": verdict, "accepted": list(accepted)}


def test_false_blocks_are_the_ones_duckdb_would_plan(kora_db):
    # No saved run has a false block, so this trace is built from
    # real SQL: the h2 query once it runs, blocked with the old
    # checker's message, and the h4 query EXPLAIN really refused.
    refused = explain(H4_AMBIGUOUS, kora_db)
    trace = (blocked(ALIAS_REUSED, OLD_MESSAGE)
             + blocked(H4_AMBIGUOUS, refused))
    counts = measure_guards(record_for(trace), kora_db)
    assert counts["blocked"] == 2
    assert counts["false_blocks"] == 1
    assert counts["misdirected_blocks"] == 0
    assert trace[1]["false_block"] is True
    assert trace[3]["false_block"] is False


def test_a_block_with_the_wrong_reason_is_misdirected(kora_db):
    # The saved h2 run: DuckDB refuses this query too, but because a
    # row is compared to a two-column subquery, not for region.
    trace = blocked(H2_ALIAS_REUSED, OLD_MESSAGE)
    counts = measure_guards(record_for(trace), kora_db)
    assert counts["false_blocks"] == 0
    assert counts["misdirected_blocks"] == 1
    assert "Subquery returns 2 columns" in trace[1]["database_says"]


def test_right_in_the_text_but_scored_wrong_is_counted(kora_db):
    accepted = [{"kind": k, "value": v}
                for k, v in accepted_answers(H2, kora_db)]
    answer = {"value": H2_RIGHT_IN_TEXT,
              "number": H2_RIGHT_IN_TEXT_NUMBER}
    record = record_for([], answer, "WRONG", accepted)
    counts = measure_guards(record, kora_db)
    assert counts["answered_right_but_scored_wrong"] == 1
    assert record["verdict"] == "WRONG"


def test_old_result_files_still_rescore(kora_db, tmp_path):
    old = [record_for(blocked(H2_ALIAS_REUSED, OLD_MESSAGE),
                      {"value": H2_RIGHT_IN_TEXT, "unit": "USD",
                       "number": H2_RIGHT_IN_TEXT_NUMBER, "sql": "x",
                       "rows_used": 1, "explanation": "x"}, "WRONG")]
    path = tmp_path / "scorecard_old.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    assert rescore(path, kora_db) == 0
    saved = json.loads((tmp_path / "scorecard_old_rescored.json")
                       .read_text(encoding="utf-8"))
    assert saved["meta"]["original_meta"] is None
    assert saved["meta"]["rescored_from"] == "scorecard_old.json"
    record = saved["records"][0]
    assert record["verdict"] == "WRONG"
    assert record["misdirected_blocks"] == 1
    assert saved["totals"]["on"]["answered_right_but_scored_wrong"] == 1
