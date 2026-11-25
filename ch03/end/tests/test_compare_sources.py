"""compare_sources.py scoring: h4's answers and --rescore."""

import json

import pytest
from agent import AgentResult
from answer import Answer
from compare_sources import main
from scoring import HARD_QUESTIONS, accepted_answers, judge

H4 = next(q for q in HARD_QUESTIONS if q.id == "h4")


def answered(number):
    """An AgentResult whose answer is just this number."""
    return AgentResult(answer=Answer(
        value=str(number), number=number, sql="{}", rows_used=1,
        explanation="Worked it out."))


def test_h4_accepts_percent_or_dollar_change(kora_db):
    accepted = accepted_answers(H4, kora_db)
    assert accepted == [("percent", pytest.approx(-6.0, abs=0.05)),
                        ("money", -7187.28)]


@pytest.mark.parametrize("number, verdict", [
    (-7187.28, "PASS"),
    (7187.28, "WRONG"),
    (-8798.09, "WRONG"),
    (-6.0, "PASS"),
    (-0.06, "PASS"),
    (6.0, "WRONG"),
])
def test_h4_verdicts(kora_db, number, verdict):
    """Down $7,187.28 or down 6% both pass. Up, or a wrong gap, fails."""
    assert judge(accepted_answers(H4, kora_db),
                 answered(number)) == verdict


def saved(source, number, verdict):
    """One record the way compare_sources.py saves it, cut down."""
    answer = {"value": str(number), "number": number, "unit": "USD",
              "sql": "{}", "rows_used": 1,
              "explanation": "Worked it out.", "assumptions": []}
    return {"run": 1, "source": source, "via": "direct", "id": "h4",
            "question": H4.question, "why_hard": H4.why_hard,
            "expected": -6.0, "accepted": [], "verdict": verdict,
            "answer": answer, "stopped_reason": "answered", "turns": 2,
            "usage": {}, "error": None, "trace": []}


def test_rescore_passes_a_saved_dollar_change(kora_db, tmp_path,
                                              capsys):
    """Judged WRONG before the dollar change counted. PASS now."""
    results = tmp_path / "compare_sources_20261125_120000.json"
    results.write_text(json.dumps([
        saved("raw_sql", -8798.09, "WRONG"),
        saved("semantic", -7187.28, "WRONG"),
    ]), encoding="utf-8")

    assert main(["--rescore", str(results), "--db", str(kora_db)]) == 0

    out = tmp_path / "compare_sources_20261125_120000_rescored.json"
    records = json.loads(out.read_text(encoding="utf-8"))
    assert [r["verdict"] for r in records] == ["WRONG", "PASS"]
    assert [a["kind"] for a in records[1]["accepted"]] == ["percent",
                                                           "money"]
    printed = capsys.readouterr().out
    assert "Passes by source:" in printed
    assert "semantic  1/1" in printed
    saved_before = json.loads(results.read_text(encoding="utf-8"))
    assert saved_before[1]["verdict"] == "WRONG"
