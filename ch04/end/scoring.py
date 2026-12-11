"""Scoring helpers shared by the scorecard and its tests.

matches() and judge() score exactly as the naive agent was scored, so
a guarded run and an unguarded run can be put side by side. The
questions and their truth SQL live in questions.py.
"""

import json
from datetime import datetime
from pathlib import Path

from agent import AgentResult
from answer import Answer
from questions import TOLERANCES

HERE = Path(__file__).resolve().parent
LEVELS = ("easy", "medium", "hard")


def matches(kind, expected, number):
    """True if the agent's number is close enough to expected."""
    if number is None:
        return False
    candidates = [number]
    if kind == "percent":
        # "Down 6%" may come back as -6 or as -0.06. Either scale is
        # fine, but the sign must be right.
        candidates = [number, number * 100]
    margin = TOLERANCES[kind]
    return any(abs(c - expected) <= margin for c in candidates)


def judge(accepted, result):
    """PASS, WRONG (a wrong number) or NO_ANSWER."""
    if result.answer is None:
        return "NO_ANSWER"
    number = result.answer.number
    if any(matches(kind, value, number) for kind, value in accepted):
        return "PASS"
    return "WRONG"


def saved_result(record):
    """Rebuild just enough of an AgentResult to judge it again."""
    answer = record.get("answer")
    if answer is None:
        return AgentResult()
    return AgentResult(answer=Answer.model_validate(answer))


def save_results(records, stem):
    """Write records to results/<stem>_<timestamp>.json."""
    folder = HERE / "results"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"{stem}_{stamp}.json"
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")
    return path


def show(number):
    """A number for the results table."""
    return "-" if number is None else f"{number:,.2f}"


def short(text, width):
    """Cut text to width, with ... if it was longer."""
    return text if len(text) <= width else text[:width - 3] + "..."
