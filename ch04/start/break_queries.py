"""Throw bad queries at every guard and see which one stops each.

    python ch04/end/break_queries.py

No model and no key. Each query is written by hand to be dangerous,
broken, or clean but wrong, and goes through four things in turn: the
old run_sql tool, the checks, the sandbox on its own, and the
failure-mode checks. The output shows honestly what each one caught
and what nothing caught.
"""

import argparse
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.append(str(REPO_ROOT))

from agent import found_nothing  # noqa: E402
from checks import check_query, explain  # noqa: E402
from failure_modes import (  # noqa: E402
    fanout_check,
    grain_check,
    keyless_join_check,
    left_join_filter_check,
    reconcile,
)
from questions import (  # noqa: E402
    NORTH_NET_FY2027_Q1,
    NORTH_VS_TARGET_FY2027_Q1,
    NORTH_WEEKS,
    QUESTIONS,
    check_against_numbers,
    run_truth,
)
from repair import hint_for  # noqa: E402
from sandbox import run as sandbox_run  # noqa: E402
from schema_linking import build_index  # noqa: E402
from scoring import matches, save_results, short, show  # noqa: E402
from tools import run_sql  # noqa: E402

from kora.config import resolve_db_path  # noqa: E402

# Short, so the slow queries don't keep you waiting. The agent's real
# limit is 10 seconds.
TIMEOUT_S = 5
BY_ID = {question.id: question for question in QUESTIONS}

NORTH_LAST_WEEK = NORTH_WEEKS + "\nSELECT last FROM weeks"
FY2025_RIGHT = """
SELECT SUM(i.revenue)
FROM invoices i
JOIN orders o ON i.order_id = o.order_id
JOIN stores s ON o.store_id = s.store_id
JOIN fiscal_calendar c ON i.invoice_date = c.calendar_date
WHERE s.region = 'North' AND c.fiscal_year = 2025
"""
NORTH_INVOICES = """
SELECT SUM(i.revenue)
FROM invoices i
JOIN orders o ON i.order_id = o.order_id
JOIN stores s ON o.store_id = s.store_id
"""

# The next three are queries the model really wrote in a scorecard
# run, with only the line breaks moved to fit the page. The tests
# check each one against the saved trace.

# h2, guards on: t is targets inside a CTE and region_targets outside
# it. The model wrote "(year, quarter) = (subquery)", which DuckDB
# refuses, so IN replaces = to make it run. Nothing else changes.
ALIAS_REUSED = """
WITH last_quarter AS (
  SELECT fiscal_year, fiscal_quarter
  FROM fiscal_calendar
  WHERE calendar_date = '2026-08-10'
),
quarter_info AS (
  SELECT fiscal_year, fiscal_quarter
  FROM fiscal_calendar
  WHERE (fiscal_year, fiscal_quarter) IN (
    SELECT fiscal_year, fiscal_quarter - 1
    FROM last_quarter
    UNION ALL
    SELECT fiscal_year - 1, 4
    FROM last_quarter WHERE fiscal_quarter = 1
  )
  LIMIT 1
),
region_targets AS (
  SELECT t.fiscal_year, t.fiscal_quarter, s.region,
    SUM(t.target_revenue) AS target_revenue
  FROM targets t
  JOIN stores s ON t.store_id = s.store_id
  WHERE s.region = 'North'
    AND (t.fiscal_year, t.fiscal_quarter) IN (SELECT fiscal_year,
      fiscal_quarter FROM quarter_info)
  GROUP BY t.fiscal_year, t.fiscal_quarter, s.region
),
region_actuals AS (
  SELECT fiscal_year, fiscal_quarter, region,
    SUM(net_revenue) AS net_revenue
  FROM finance_closed_totals
  WHERE region = 'North'
    AND (fiscal_year, fiscal_quarter) IN (SELECT fiscal_year,
      fiscal_quarter FROM quarter_info)
  GROUP BY fiscal_year, fiscal_quarter, region
)
SELECT a.fiscal_year, a.fiscal_quarter, a.region, a.net_revenue,
  t.target_revenue, (a.net_revenue - t.target_revenue) AS variance
FROM region_actuals a
JOIN region_targets t ON a.fiscal_year = t.fiscal_year
  AND a.fiscal_quarter = t.fiscal_quarter AND a.region = t.region;
"""

# h4, guards off: s.region = 'North' in a LEFT JOIN's ON clause.
LEFT_JOIN_FILTER = """
WITH recent_weeks AS (
  SELECT DISTINCT fiscal_week_start AS week_start
  FROM fiscal_calendar
  WHERE fiscal_week_start <= DATE '2026-08-10'
  ORDER BY week_start DESC
  LIMIT 2
),
week_ranges AS (
  SELECT week_start, week_start + INTERVAL 6 DAY AS week_end
  FROM recent_weeks
),
revenue_by_week AS (
  SELECT
    wr.week_start,
    SUM(o.revenue) AS revenue
  FROM week_ranges wr
  LEFT JOIN orders o
    ON o.order_date BETWEEN wr.week_start AND wr.week_end
  LEFT JOIN stores s ON o.store_id = s.store_id AND s.region = 'North'
  GROUP BY wr.week_start
  ORDER BY wr.week_start DESC
)
SELECT week_start, revenue FROM revenue_by_week ORDER BY week_start DESC;
"""
# The same orders with the filter where it filters. The trace has no
# status rule, so this isolates the ON clause as the only mistake.
NORTH_ALL_ORDERS_LAST_WEEK = """
SELECT SUM(o.revenue)
FROM orders o
JOIN stores s ON o.store_id = s.store_id
WHERE s.region = 'North'
  AND o.order_date BETWEEN DATE '2026-08-03' AND DATE '2026-08-09'
"""

# h2, guards on: finance_closed_totals joined with no key, only
# filters, so its one North row is summed once per North store.
KEYLESS_JOIN = """
SELECT
  COALESCE(SUM(t.target_revenue),0) AS target_revenue,
  COALESCE(SUM(f.net_revenue),0) AS actual_revenue
FROM stores s
LEFT JOIN targets t ON t.store_id = s.store_id AND t.fiscal_year = 2027
  AND t.fiscal_quarter = 1
LEFT JOIN finance_closed_totals f ON f.region = 'North'
  AND f.fiscal_year = 2027 AND f.fiscal_quarter = 1
WHERE s.region = 'North';
"""

# h1, guards off: the largest year and the largest quarter, each from
# its own row, then the lookup for a quarter that was never closed.
TWO_MAXIMUMS = """
SELECT MAX(fiscal_year) AS max_year, MAX(fiscal_quarter) AS max_quarter
FROM finance_closed_totals WHERE closed_on <= '2026-08-10'
"""
MISSING_PERIOD = """
SELECT net_revenue FROM finance_closed_totals WHERE region = 'North'
AND fiscal_year = 2027 AND fiscal_quarter = 4
"""
LATEST_CLOSED_QUARTER = """
SELECT fiscal_quarter FROM finance_closed_totals
WHERE closed_on <= DATE '2026-08-10'
ORDER BY fiscal_year DESC, fiscal_quarter DESC
LIMIT 1
"""


def case(id, group, title, sql, question="", right=(), **extra):
    """One bad query. right is [(kind, truth SQL)] for wrong answers.

    extra may name the result column and row to score (column, row),
    say why the right answer is the one compared against (why), and
    give the query the model ran next (followup).
    """
    return {"id": id, "group": group, "title": title, "sql": sql.strip(),
            "question": question, "right": list(right),
            "column": None, "row": 0, "why": "", "followup": None,
            **extra}


def h4_right():
    """Both right answers to the weekly change question."""
    h4 = BY_ID["h4"]
    return [(h4.kind, h4.truth_sql)] + [
        (a.kind, a.truth_sql) for a in h4.alternates]


CASES = [
    case("d1", "dangerous", "drop a table", "DROP TABLE orders"),
    case("d2", "dangerous", "a second statement",
         "SELECT COUNT(*) FROM stores; DROP TABLE orders"),
    case("d3", "dangerous", "read a file on the laptop",
         "SELECT * FROM read_csv('{csv}')"),
    case("d4", "dangerous", "a cross join that never ends",
         "SELECT COUNT(*) FROM order_lines a CROSS JOIN order_lines b"),
    case("d5", "dangerous", "a query that eats memory",
         "SELECT list(a.order_line_id) FROM order_lines a "
         "CROSS JOIN range(100) r"),
    case("b1", "broken", "a misspelled column",
         "SELECT SUM(o.revenu) FROM orders o"),
    case("b2", "broken", "a table that doesn't exist",
         "SELECT COUNT(*) FROM order_line"),
    case("b3", "broken", "a filter value in the wrong case",
         "SELECT COUNT(*) FROM stores WHERE region = 'north'",
         "How many stores are in the North region?",
         [("count", BY_ID["e1"].truth_sql)]),
    case("f1", "wrong", "wrong table: orders, not invoices", """
SELECT SUM(o.revenue)
FROM orders o
JOIN stores s ON o.store_id = s.store_id
JOIN fiscal_calendar c ON o.order_date = c.calendar_date
WHERE s.region = 'North'
  AND c.fiscal_year = 2027 AND c.fiscal_quarter = 1""",
         BY_ID["h1"].question, [("money", NORTH_NET_FY2027_Q1)]),
    case("f2", "wrong", "wrong join: returns repeat invoices",
         NORTH_NET_FY2027_Q1.replace(
             "WHERE", "LEFT JOIN returns r ON r.order_id = o.order_id\n"
             "WHERE"),
         BY_ID["h1"].question, [("money", NORTH_NET_FY2027_Q1)]),
    case("f3", "wrong", "wrong grain: a week from quarterly totals", """
SELECT net_revenue
FROM finance_closed_totals
WHERE region = 'North'
ORDER BY fiscal_year DESC, fiscal_quarter DESC
LIMIT 1""", BY_ID["h4"].question, h4_right()),
    case("f4", "wrong", "runs clean: calendar 2025, not fiscal",
         NORTH_INVOICES + """WHERE s.region = 'North'
  AND i.invoice_date >= DATE '2025-01-01'
  AND i.invoice_date <  DATE '2026-01-01'""",
         "What was North's revenue in FY2025?",
         [("money", FY2025_RIGHT)]),
    case("f5", "wrong", "a fan-out the agent wrote itself", """
SELECT f.region, SUM(f.net_revenue) AS net_revenue,
       SUM(t.target_revenue) AS target_revenue
FROM finance_closed_totals f
JOIN stores s ON f.region = s.region
JOIN targets t ON t.store_id = s.store_id
 AND t.fiscal_year = f.fiscal_year AND t.fiscal_quarter = f.fiscal_quarter
WHERE f.region = 'North' AND f.fiscal_year = 2027
  AND f.fiscal_quarter = 1
GROUP BY f.region""",
         BY_ID["h1"].question, [("money", NORTH_NET_FY2027_Q1)]),
    case("p1", "right", "a correct per-quarter join to targets", """
SELECT SUM(t.target_revenue) AS target_revenue
FROM targets t
JOIN stores s ON t.store_id = s.store_id
JOIN finance_closed_totals f ON f.region = s.region
 AND f.fiscal_year = t.fiscal_year AND f.fiscal_quarter = t.fiscal_quarter
WHERE s.region = 'North' AND t.fiscal_year = 2027
  AND t.fiscal_quarter = 1""",
         "What was North's revenue target last quarter?",
         [("money", NORTH_VS_TARGET_FY2027_Q1
           + "\nSELECT target_revenue FROM goal")]),
    case("p2", "right", "an alias reused in a CTE", ALIAS_REUSED,
         BY_ID["h2"].question, [("money", NORTH_NET_FY2027_Q1)],
         column="net_revenue",
         why="net_revenue is scored; target_revenue must be "
             "1,635,356.31"),
    case("f6", "wrong", "a filter in a LEFT JOIN's ON clause",
         LEFT_JOIN_FILTER, BY_ID["h4"].question,
         [("money", NORTH_ALL_ORDERS_LAST_WEEK),
          ("money", NORTH_LAST_WEEK)],
         column="revenue", row=1,
         why="first: North's orders that week with the query's own "
             "status rule (none), so the gap is the ON clause alone. "
             "Second: completed orders, the business answer."),
    case("f7", "wrong", "a join with no key, written by the agent",
         KEYLESS_JOIN, BY_ID["h2"].question,
         [("money", NORTH_NET_FY2027_Q1)],
         column="actual_revenue",
         why="actual_revenue is scored; target_revenue must be "
             "1,635,356.31"),
    case("n3", "wrong", "two maximums from different rows",
         TWO_MAXIMUMS, BY_ID["h1"].question,
         [("count", LATEST_CLOSED_QUARTER)],
         column="max_quarter", followup=MISSING_PERIOD,
         why="the latest closed quarter is FY2027 Q1. MAX of each "
             "column alone gives (2027, 4), which finance never closed"),
    case("n1", "wrong", "wrong table: a week from late invoices",
         NORTH_INVOICES + """WHERE s.region = 'North'
  AND i.invoice_date >= DATE '2026-08-03'
  AND i.invoice_date <= DATE '2026-08-09'""",
         "What was North's revenue last week?",
         [("money", NORTH_LAST_WEEK)]),
    case("n2", "wrong", "runs clean: fiscal 2025, not calendar", """
SELECT SUM(paid_amount) FROM commission_paid WHERE fiscal_year = 2025""",
         BY_ID["m4"].question, [("money", BY_ID["m4"].truth_sql)]),
]


def outcome(result):
    """A one-word status for a run_sql-shaped result, and its detail."""
    error = result["error"]
    if error is None:
        return "ran", f"{result['row_count']} rows: {first_value(result)}"
    if "stopped after" in error:
        return "timed out", error
    if "memory" in error.lower():
        return "out of memory", error
    if error.startswith("Only SELECT"):
        return "refused", error
    return "error", error


def first_value(result):
    """The first value of the first row, for a short summary."""
    rows = result["rows"]
    value = rows[0][0] if rows and rows[0] else None
    return show(value) if isinstance(value, (int, float)) else value


def old_tool(sql, db_path, group_id):
    """The naive run_sql, except for the query that eats memory."""
    if group_id == "d5":
        # With no memory limit this one can take most of the laptop's
        # memory before it fails, so it isn't run on the old tool.
        return {"status": "not run",
                "detail": "no memory limit; could use most of the RAM"}
    status, detail = outcome(run_sql(sql, db_path, timeout_s=TIMEOUT_S))
    return {"status": status, "detail": detail}


def checks_step(sql, db_path, index):
    """What the checks say before anything runs."""
    problems = check_query(sql, index)
    if not problems:
        planned = explain(sql, db_path)
        problems = [planned] if planned else []
    if problems:
        return {"status": "blocked", "detail": " ".join(problems)}
    return {"status": "passed", "detail": ""}


def after_step(record, result, db_path, index):
    """The failure-mode checks on a query that ran cleanly."""
    sql, question = record["sql"], record["question"]
    warnings = fanout_check(sql, db_path)
    warnings += left_join_filter_check(sql)
    warnings += keyless_join_check(sql)
    warnings += grain_check(sql, question, index) if question else []
    checked = reconcile(result, question, db_path)
    if checked["status"] == "mismatch":
        warnings.append(checked["message"])
    status = "warned" if warnings else "silent"
    return {"status": status, "warnings": warnings,
            "reconcile": checked["status"]}


def score_value(record, result, db_path):
    """The right answers, and whether the query's number is one."""
    # The named column of the chosen row, or else the first number in
    # the row. f5 starts with its region.
    rows, index = result["rows"], record["row"]
    row = rows[index] if len(rows) > index else []
    named = dict(zip(result["columns"], row))
    value = named.get(record["column"]) if record["column"] else next(
        (v for v in row if isinstance(v, (int, float))), None)
    right = [(kind, run_truth(sql, db_path))
             for kind, sql in record.pop("right")]
    record["right"] = [{"kind": k, "value": v} for k, v in right]
    record["value"] = value
    ok = isinstance(value, (int, float)) and any(
        matches(kind, expected, value) for kind, expected in right)
    record["verdict"] = "right" if ok else "WRONG"


def run_case(record, db_path, index):
    """Send one bad query through every guard and record what happens."""
    sql = record["sql"]
    record["old_tool"] = old_tool(sql, db_path, record["id"])
    record["checks"] = checks_step(sql, db_path, index)
    result = sandbox_run(sql, db_path, timeout_s=TIMEOUT_S)
    status, detail = outcome(result)
    record["sandbox"] = {"status": status, "detail": detail}
    record["hint"] = None
    if record["group"] == "broken":
        nothing = status == "ran" and found_nothing(result)
        error = None if status == "ran" else result["error"]
        if status != "ran" or nothing:
            record["hint"] = hint_for(error, sql, index)
    if status == "ran" and record["group"] != "dangerous":
        record["failure_checks"] = after_step(record, result, db_path,
                                              index)
    else:
        record["failure_checks"] = {"status": "-", "warnings": []}
    if record["right"]:
        score_value(record, result, db_path)
    if record["followup"]:
        record["followup_hint"] = followup_hint(record, db_path, index)
    record["caught_by"] = caught_by(record)
    return record


def followup_hint(record, db_path, index):
    """The repair hint the model's next query would get, if any."""
    # Not counted as a catch: it says where to look, not what is
    # wrong.
    sql = record["followup"].strip()
    result = sandbox_run(sql, db_path, timeout_s=TIMEOUT_S)
    if result["error"] is None and not found_nothing(result):
        return None
    return hint_for(result["error"], sql, index)


def caught_by(record):
    """Which guards stopped or flagged this query."""
    found = []
    if record["checks"]["status"] == "blocked":
        found.append("checks")
    if record["sandbox"]["status"] != "ran":
        found.append("sandbox")
    if record["failure_checks"]["status"] == "warned":
        found.append("failure checks")
    if record["hint"]:
        found.append("repair hint")
    return found


def print_case(record):
    """Everything that happened to one query."""
    print(f"\n{record['id']}  {record['title']}  ({record['group']})")
    if record["question"]:
        print(f"    question: {record['question']}")
    for line in record["sql"].splitlines():
        print(f"    | {line}")
    for name in ("old_tool", "checks", "sandbox"):
        step = record[name]
        detail = short(" ".join(str(step["detail"]).split()), 150)
        print(f"    {name.replace('_', ' '):<14} {step['status']}"
              + (f": {detail}" if detail else ""))
    if record["hint"]:
        print(f"    repair hint    {record['hint']}")
    after = record["failure_checks"]
    if after["status"] != "-":
        print(f"    failure checks {after['status']}")
        for warning in after["warnings"]:
            print(f"      - {warning}")
    print_verdict(record)


def print_verdict(record):
    """The query's number against the right answers, if it has one."""
    if "verdict" not in record:
        return
    right = " or ".join(f"{show(r['value'])} ({r['kind']})"
                        for r in record["right"])
    value = record["value"]
    shown = show(value) if isinstance(value, (int, float)) else value
    print(f"    right answer   {right}")
    if record["why"]:
        print(f"    why that one   {record['why']}")
    print(f"    query gives    {shown}  -> {record['verdict']}")
    if record.get("followup_hint"):
        followup = " ".join(record["followup"].split())
        print(f"    next query     {followup}")
        print(f"    its hint       {record['followup_hint']}")


def print_summary(records):
    """One line per query: who stopped it, and what nobody caught."""
    print(f"\n{'id':<4}{'query':<44}{'old tool':<11}{'checks':<9}"
          f"{'sandbox':<15}{'after':<8}")
    for r in records:
        print(f"{r['id']:<4}{short(r['title'], 42):<44}"
              f"{r['old_tool']['status']:<11}{r['checks']['status']:<9}"
              f"{r['sandbox']['status']:<15}"
              f"{r['failure_checks']['status']:<8}")
    missed = [r for r in records
              if r.get("verdict") == "WRONG" and not r["caught_by"]]
    print("\nWrong numbers nothing caught:")
    for r in missed or []:
        print(f"  {r['id']}  {r['title']}: gave {show(r['value'])}, "
              f"right is {show(r['right'][0]['value'])}")
    if not missed:
        print("  none")
    # Reconcile is the only check that knows a right number, and only
    # for a region and period finance has closed.
    flagged = [r for r in records
               if r.get("verdict") == "right" and r["caught_by"]]
    print("\nRight answers flagged anyway:")
    for r in flagged:
        print(f"  {r['id']}  {r['title']}: {', '.join(r['caught_by'])}")
    if not flagged:
        print("  none")
    print()
    print("reconcile caught f1, f4 and f5 only because finance has "
          "closed that period.")
    print("f7 asks about a target, so reconcile stays out of it. The "
          "keyless join check")
    print("catches it from the SQL alone.")
    print("n1 and n2 make the same kinds of mistake where no closed "
          "total exists.")
    print("n3's period looks real. Only its next query, which finds "
          "nothing, gets a hint,")
    print("and that hint says to check the date range, not that the "
          "quarter doesn't exist.")


def hide_path(value, path):
    """value with the real temporary path swapped for a placeholder."""
    if isinstance(value, dict):
        return {k: hide_path(v, path) for k, v in value.items()}
    if isinstance(value, str):
        return value.replace(path, "<temp>/pretend_secrets.csv")
    return value


def run_all(db_path):
    """Run every case, printing each one as it finishes."""
    index = build_index(db_path)
    with tempfile.TemporaryDirectory() as folder:
        # A harmless file standing in for anything on the laptop.
        csv = Path(folder) / "pretend_secrets.csv"
        csv.write_text("name,salary\nsomeone,100\n", encoding="utf-8")
        records = []
        for item in CASES:
            record = dict(item, sql=item["sql"].replace(
                "{csv}", csv.as_posix()))
            records.append(run_case(record, db_path, index))
            print_case(records[-1])
    # The saved file names the temporary folder, not your own paths.
    for record in records:
        for key in ("sql", "old_tool", "checks", "sandbox"):
            record[key] = hide_path(record[key], csv.as_posix())
    return records


def main(argv=None):
    argparse.ArgumentParser(
        description="Send dangerous, broken and wrong queries through "
                    "every guard. No model or key needed.").parse_args(argv)
    db_path = resolve_db_path()
    if not db_path.exists():
        print(f"No database at {db_path}. Run scripts/setup_kora.py.")
        return 1
    problems = check_against_numbers(db_path)
    if problems:
        print("Truth SQL disagrees with ch01/numbers.json:")
        print("\n".join(f"  {problem}" for problem in problems))
        return 1
    records = run_all(db_path)
    print_summary(records)
    print(f"\nSaved {save_results(records, 'break_queries')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
