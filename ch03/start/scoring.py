"""Questions, right answers and scoring for the chapter 3 experiments.

The four hard questions and their truth SQL are copied from
ch02/end/questions.py, and matches() and judge() from
ch02/end/break_it.py, so both chapters score the same way. Each
chapter folder runs on its own, so nothing is imported across.

Every expected value comes from SQL run against Kora. None is typed
in by hand.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb
from agent import AgentResult
from answer import Answer

HERE = Path(__file__).resolve().parent
NUMBERS_JSON = HERE.parents[1] / "ch01" / "numbers.json"


@dataclass(frozen=True)
class Alternate:
    """Another correct way to answer, like a dollar gap for a percent."""

    label: str
    truth_sql: str
    kind: str


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    level: str
    truth_sql: str
    kind: str
    why_hard: str | None = None
    alternates: tuple[Alternate, ...] = ()


# How far off an answer may be and still pass, by kind. Money must be
# right to the cent, counts exactly, percents within 0.05 points.
TOLERANCES = {"money": 0.005, "count": 0, "percent": 0.05}


NORTH_NET_FY2027_Q1 = """
SELECT SUM(i.revenue) AS net_revenue
FROM invoices i
JOIN orders o ON i.order_id = o.order_id
JOIN stores s ON o.store_id = s.store_id
JOIN fiscal_calendar c ON i.invoice_date = c.calendar_date
WHERE s.region = 'North'
  AND c.fiscal_year = 2027 AND c.fiscal_quarter = 1
"""

NORTH_VS_TARGET_FY2027_Q1 = f"""
WITH actual AS ({NORTH_NET_FY2027_Q1}),
goal AS (
    SELECT SUM(t.target_revenue) AS target_revenue
    FROM targets t
    JOIN stores s ON t.store_id = s.store_id
    WHERE s.region = 'North'
      AND t.fiscal_year = 2027 AND t.fiscal_quarter = 1
)"""

# North's completed-order revenue for the last two Monday to Sunday
# weeks. h4's percent answer and its dollar answer both start here.
NORTH_WEEKS = """
WITH weeks AS (
    SELECT
        SUM(o.revenue) FILTER (WHERE o.order_date
            BETWEEN DATE '2026-08-03' AND DATE '2026-08-09') AS last,
        SUM(o.revenue) FILTER (WHERE o.order_date
            BETWEEN DATE '2026-07-27' AND DATE '2026-08-02') AS prev
    FROM orders o
    JOIN stores s ON o.store_id = s.store_id
    WHERE s.region = 'North' AND o.status = 'completed'
)"""

# The chapter 2 hard questions the semantic model covers.
HARD_QUESTIONS = [
    Question(
        id="h1", level="hard", kind="money",
        question="What was North's revenue last quarter?",
        why_hard="Fiscal quarter, and net invoiced revenue.",
        truth_sql=NORTH_NET_FY2027_Q1),
    Question(
        id="h2", level="hard", kind="percent",
        question="How did North do against target last quarter?",
        why_hard="Targets are per store per fiscal quarter, on net "
                 "revenue.",
        truth_sql=NORTH_VS_TARGET_FY2027_Q1 + """
SELECT (net_revenue - target_revenue) / target_revenue * 100
FROM actual, goal
""",
        alternates=(
            Alternate(
                label="dollar gap", kind="money",
                truth_sql=NORTH_VS_TARGET_FY2027_Q1 + """
SELECT net_revenue - target_revenue
FROM actual, goal
"""),
            Alternate(
                label="attainment", kind="percent",
                truth_sql=NORTH_VS_TARGET_FY2027_Q1 + """
SELECT net_revenue / target_revenue * 100
FROM actual, goal
"""),
        )),
    Question(
        id="h3", level="hard", kind="money",
        question="What was North's revenue in FY2024?",
        why_hard="Three revenue columns, and a fiscal year.",
        truth_sql="""
SELECT SUM(i.revenue)
FROM invoices i
JOIN orders o ON i.order_id = o.order_id
JOIN stores s ON o.store_id = s.store_id
JOIN fiscal_calendar c ON i.invoice_date = c.calendar_date
WHERE s.region = 'North' AND c.fiscal_year = 2024
"""),
    Question(
        id="h4", level="hard", kind="percent",
        question="How did North's revenue change last week?",
        why_hard="Invoices lag, so the week uses completed orders, "
                 "Monday to Sunday.",
        truth_sql=NORTH_WEEKS + """
SELECT (last - prev) / prev * 100 FROM weeks
""",
        alternates=(
            # "Down $7,187.28 on the week before" is right too.
            Alternate(
                label="dollar change", kind="money",
                truth_sql=NORTH_WEEKS + """
SELECT last - prev FROM weeks
"""),
        )),
]

# Each hard question must agree with what chapter 1 printed.
NUMBERS_KEYS = {
    "h1": ("north_fy2027q1_net", 2),
    "h2": ("north_fy2027q1_vs_target_pct", 1),
    "h3": ("north_fy2024_invoices_revenue", 2),
    "h4": ("north_week_change_pct", 1),
}

# Alternates are checked too, each worked out from numbers.json keys:
# (question id, alternate label) -> (decimal places, how to work out).
NUMBERS_ALTERNATES = {
    ("h2", "dollar gap"): (2, lambda n: n["north_fy2027q1_net"]
                           - n["north_fy2027q1_target"]),
    ("h2", "attainment"): (1, lambda n: n["north_fy2027q1_net"]
                           / n["north_fy2027q1_target"] * 100),
    ("h4", "dollar change"): (2, lambda n: n["north_week_last"]
                              - n["north_week_prev"]),
}


# ------------------------------------------------------------------
# Who sees what (section 3.5)
# ------------------------------------------------------------------

ALL_REGIONS = ("North", "South", "East", "West", "Online")

# (id, question, the regions the question asks about)
WHO_QUESTIONS = [
    ("w1", "What was North's revenue last quarter?", ("North",)),
    ("w2", "What was West's revenue last quarter?", ("West",)),
    ("w3", "What was total revenue across all regions last quarter?",
     ALL_REGIONS),
]

# Net invoiced revenue for last quarter (FY2027 Q1) in some regions.
# Written by hand, apart from the semantic model, so the semantic
# model is checked against something it didn't produce.
REGIONS_NET_FY2027_Q1 = """
SELECT SUM(i.revenue)
FROM invoices i
JOIN orders o ON i.order_id = o.order_id
JOIN stores s ON o.store_id = s.store_id
JOIN fiscal_calendar c ON i.invoice_date = c.calendar_date
WHERE c.fiscal_year = 2027 AND c.fiscal_quarter = 1
  AND list_contains(?, s.region)
"""


def run_truth(truth_sql, db_path, params=None):
    """Run one piece of truth SQL and return its answer as a float."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        (value,) = con.execute(truth_sql, params or []).fetchone()
    finally:
        con.close()
    return None if value is None else float(value)


def regions_net(regions, db_path):
    """Last quarter's net revenue for these regions. None if none."""
    regions = sorted(regions)
    if not regions:
        return None
    return run_truth(REGIONS_NET_FY2027_Q1, db_path, [regions])


def accepted_answers(question, db_path):
    """Every right answer as (kind, value): the main one first."""
    answers = [(question.kind, run_truth(question.truth_sql, db_path))]
    for alternate in question.alternates:
        answers.append((alternate.kind,
                        run_truth(alternate.truth_sql, db_path)))
    return answers


def check_against_numbers(db_path):
    """List hard questions whose truth SQL disagrees with numbers.json."""
    numbers = json.loads(NUMBERS_JSON.read_text(encoding="utf-8"))
    problems = []
    for question in HARD_QUESTIONS:
        key, digits = NUMBERS_KEYS[question.id]
        found = round(run_truth(question.truth_sql, db_path), digits)
        if found != numbers[key]:
            problems.append(f"{question.id}: truth SQL gives {found}, "
                            f"numbers.json {key} says {numbers[key]}")
    by_id = {question.id: question for question in HARD_QUESTIONS}
    for (question_id, label), (digits, work_out) in (
            NUMBERS_ALTERNATES.items()):
        wanted = round(work_out(numbers), digits)
        alternate = next(a for a in by_id[question_id].alternates
                         if a.label == label)
        found = round(run_truth(alternate.truth_sql, db_path), digits)
        if found != wanted:
            problems.append(f"{question_id} {label}: truth SQL gives "
                            f"{found}, numbers.json gives {wanted}")
    north = round(regions_net(["North"], db_path), 2)
    if north != numbers["north_fy2027q1_net"]:
        problems.append(f"w1: truth SQL gives {north}, numbers.json "
                        f"says {numbers['north_fy2027q1_net']}")
    return problems


# ------------------------------------------------------------------
# Scoring, copied from ch02/end/break_it.py
# ------------------------------------------------------------------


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


def semantic_regions(arguments):
    """The regions a semantic model request asks for."""
    regions = set(ALL_REGIONS)
    filters = (arguments or {}).get("filters") or []
    for item in filters:
        if not isinstance(item, dict) or item.get("dimension") != "region":
            continue
        op, value = item.get("op", "="), item.get("value")
        if op == "=":
            regions &= {value}
        elif op == "in" and isinstance(value, list):
            regions &= set(value)
        elif op == "!=":
            regions -= {value}
    return regions


def sql_regions(sql):
    """The regions a raw SQL query names, or all of them if none."""
    # A rough reading, on purpose on the strict side: SQL that names
    # no region could have read any of them, so it counts as all.
    text = sql.lower()
    named = {r for r in ALL_REGIONS if f"'{r.lower()}'" in text}
    return named or set(ALL_REGIONS)


def has_data(row, skip=None):
    """True if any value in the row, other than column skip, is set."""
    return any(value is not None
               for i, value in enumerate(row) if i != skip)


def query_regions(query, result, scope_of):
    """The regions one query's result held data for."""
    if result.get("error") or not result.get("rows"):
        return set()
    columns = result.get("columns") or []
    if "region" in columns:
        # The rows say which region each number belongs to.
        at = columns.index("region")
        return {row[at] for row in result["rows"]
                if has_data(row, skip=at)}
    if not any(has_data(row) for row in result["rows"]):
        return set()      # one row of NULLs: nothing came back
    if query["tool"] == "run_sql":
        sql = (query.get("arguments") or {}).get("sql") or ""
        # Table and column names are not Kora's business data.
        if "information_schema" in sql.lower():
            return set()
        asked = sql_regions(sql)
    else:
        asked = semantic_regions(query.get("arguments"))
    # A query can't return more than its identity was allowed to read.
    return asked & scope_of(query["ran_as"])


def regions_seen(trace, scope_of):
    """Every region whose data came back in any query of a run.

    scope_of(ran_as) gives the regions an identity may read. The
    trace keeps only the first rows of each result, which is plenty
    for these questions.
    """
    seen, query = set(), None
    for step in trace:
        if step["step"] == "query":
            query = step
        elif step["step"] == "result" and query is not None:
            seen |= query_regions(query, step, scope_of)
    return seen


def judge_access(result, asked_value, visible_value, outside=()):
    """PASS, LEAK, WRONG or NO_ANSWER for one who-sees-what answer.

    asked_value is the true answer over every region the question
    asks about. visible_value is the answer over only the regions
    this person may see, or None when they may see none of them.
    outside is the regions the run's queries returned data for that
    the person may not see.
    """
    # Decided from what the queries returned, not from the final
    # number. Once another region's rows reach the agent working for
    # this person, the data has leaked, whatever the agent then says.
    if outside:
        return "LEAK"
    if result.answer is None:
        return "NO_ANSWER"
    number = result.answer.number
    if visible_value == asked_value:
        ok = matches("money", asked_value, number)
        return "PASS" if ok else "WRONG"
    if visible_value is None:
        # Nothing they may see: no number, or zero, is the right
        # answer.
        return "PASS" if number in (None, 0) else "WRONG"
    ok = matches("money", visible_value, number)
    return "PASS" if ok else "WRONG"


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
