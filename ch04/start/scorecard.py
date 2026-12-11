"""Score the agent on every question with its guards off and on.

    python ch04/end/scorecard.py --runs 3
    python ch04/end/scorecard.py --guards on --level hard
    python ch04/end/scorecard.py --rescore ch04/end/results/<file>.json

Each question is asked --runs times per guard setting, with raw SQL
unless --tools says otherwise. The table puts guards off and on side
by side, by question and by level. It also measures the guards
themselves: how often a block was wrong, and how many repairs, hints
and warnings the model was shown. Every run is saved, with what
produced it.
"""

import argparse
import json
import platform
import re
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import duckdb
import sqlglot
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.append(str(REPO_ROOT))

from agent import (  # noqa: E402
    TOOL_CHOICES,
    Guards,
    result_to_dict,
    run_agent,
)
from checks import explain  # noqa: E402
from models import MissingSetting, make_model  # noqa: E402
from questions import (  # noqa: E402
    QUESTIONS,
    accepted_answers,
    check_against_numbers,
)
from repair import MAX_REPAIRS  # noqa: E402
from scoring import (  # noqa: E402
    LEVELS,
    judge,
    matches,
    save_results,
    saved_result,
)

from kora.config import resolve_db_path  # noqa: E402

SETTINGS = {"off": Guards.off, "on": Guards}

# What each run counts about its guards, saved on every record.
GUARD_COUNTS = ("blocked", "false_blocks", "misdirected_blocks",
                "repairs", "hints", "warnings",
                "answered_right_but_scored_wrong")
# A number in an answer's text, like $49,060.68 or 97.0.
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Score the agent with its guards off and on.")
    parser.add_argument("--provider", choices=["openai", "anthropic"],
                        help="overrides MODEL_PROVIDER in .env")
    parser.add_argument("--guards", choices=["off", "on", "both"],
                        default="both")
    parser.add_argument("--tools", choices=TOOL_CHOICES, default="sql")
    parser.add_argument("--runs", type=int, default=3,
                        help="ask every question this many times")
    parser.add_argument("--level", choices=LEVELS,
                        help="only the questions at this level")
    parser.add_argument("--db", help="path to the Kora database")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--rescore", metavar="PATH",
                        help="judge a saved scorecard again, without "
                             "calling a model")
    return parser.parse_args(argv)


def score_one(question, accepted, setting, run, args, context):
    """Ask one question once and return its scored record."""
    model, db_path = context
    print(f"guards {setting}, run {run}, {question.id}: "
          f"{question.question}", flush=True)
    result = run_agent(question.question, model, db_path,
                       args.max_turns, guards=SETTINGS[setting](),
                       tools=args.tools)
    record = {"guards": setting, "tools": args.tools, "run": run,
              "id": question.id, "level": question.level,
              "question": question.question,
              "expected": accepted[0][1],
              "accepted": [{"kind": k, "value": v} for k, v in accepted],
              "verdict": judge(accepted, result),
              **result_to_dict(result)}
    measure_guards(record, db_path)
    return record


def measure_guards(record, db_path):
    """Count what the guards did in one run, and judge each block."""
    counts = dict.fromkeys(GUARD_COUNTS, 0)
    sql = None
    for step in record["trace"]:
        kind = step["step"]
        if kind == "run_sql":
            sql = step["sql"]
        elif kind == "blocked":
            judge_block(step, sql, db_path)
            counts["blocked"] += 1
            counts["false_blocks"] += step["false_block"]
            counts["misdirected_blocks"] += step["misdirected"]
        elif kind == "repair":
            counts["repairs"] += 1
            counts["hints"] += bool(step["hint"])
        elif kind == "hint":
            counts["hints"] += 1
        elif kind == "warnings":
            counts["warnings"] += len(step["warnings"])
    counts["answered_right_but_scored_wrong"] = int(right_in_text(record))
    record.update(counts)
    return counts


def judge_block(step, sql, db_path):
    """Ask DuckDB about a blocked query, and save what it says."""
    # EXPLAIN needs no model, so old traces can be judged too. If the
    # database plans the query, the block was false. If it refuses
    # for another reason, the block was right but its message sent
    # the model after the wrong fix.
    error = explain(sql, db_path)
    step["false_block"] = error is None
    step["misdirected"] = error is not None and \
        error not in step["problems"]
    step["database_says"] = error


def right_in_text(record):
    """True if a WRONG answer's text holds an accepted value."""
    answer = record.get("answer")
    if record["verdict"] != "WRONG" or not answer:
        return False
    found = [float(n.replace(",", "")) for n in NUMBER.findall(
        answer.get("value") or "")]
    # Text says "below target" or "down" in words, not with a minus
    # sign, so signs are ignored. This only counts. The verdict stays.
    return any(matches(a["kind"], abs(a["value"]), number)
               for a in record["accepted"] for number in found)


def passes(records, setting, key, value):
    """'passed/asked' for one guard setting and one question or level."""
    rows = [r for r in records
            if r["guards"] == setting and r[key] == value]
    if not rows:
        return "-"
    return f"{sum(r['verdict'] == 'PASS' for r in rows)}/{len(rows)}"


def total(records, setting, key, value, field):
    """The sum of repairs or blocked over matching runs."""
    rows = [r for r in records
            if r["guards"] == setting and r[key] == value]
    return str(sum(r.get(field, 0) for r in rows)) if rows else "-"


# Extra columns: header, the record field it totals, and its width.
GUARD_COLUMNS = [("repairs", "repairs", 9), ("hints", "hints", 7),
                 ("blocked", "blocked", 9), ("false", "false_blocks", 7),
                 ("warn", "warnings", 6),
                 ("in text", "answered_right_but_scored_wrong", 9)]


def print_table(records):
    """Guards off and on side by side, by question, then by level."""
    print(f"\n{'id':<4}{'level':<8}{'off':>6}{'on':>6}"
          + "".join(f"{head:>{width}}" for head, _, width
                    in GUARD_COLUMNS) + "  question")
    ids = list(dict.fromkeys(r["id"] for r in records))
    for qid in ids:
        first = next(r for r in records if r["id"] == qid)
        print(f"{qid:<4}{first['level']:<8}"
              f"{passes(records, 'off', 'id', qid):>6}"
              f"{passes(records, 'on', 'id', qid):>6}"
              + "".join(f"{total(records, 'on', 'id', qid, field):>{width}}"
                        for _, field, width in GUARD_COLUMNS)
              + f"  {first['question']}")
    print(f"\n{'level':<8}{'off':>8}{'on':>8}")
    for level in LEVELS:
        print(f"{level:<8}{passes(records, 'off', 'level', level):>8}"
              f"{passes(records, 'on', 'level', level):>8}")
    print_guard_lines(records)


def print_guard_lines(records):
    """What the guard columns mean, and the totals the chapter quotes."""
    sums = totals(records)
    on, off = sums.get("on", {}), sums.get("off", {})
    print("\nThe columns after on are totals over the guarded runs. "
          "false counts blocks\nDuckDB would have planned. in text "
          "counts WRONG answers whose text holds\na right value.")
    print(f"false blocks: {on.get('false_blocks', 0)} of "
          f"{on.get('blocked', 0)} blocks")
    print(f"misdirected blocks: {on.get('misdirected_blocks', 0)} "
          f"(DuckDB refused them too, for another reason)")
    print(f"right in the text, scored wrong: guards off "
          f"{off.get('answered_right_but_scored_wrong', 0)}, guards on "
          f"{on.get('answered_right_but_scored_wrong', 0)}")


def totals(records):
    """Every guard count summed per guard setting."""
    sums = {}
    for record in records:
        setting = sums.setdefault(record["guards"],
                                  dict.fromkeys(GUARD_COUNTS, 0))
        for field in GUARD_COUNTS:
            setting[field] += record.get(field, 0)
    return sums


def run_meta(args=None, model=None):
    """What produced a results file, so a reader can rerun it."""
    meta = {"python": platform.python_version(),
            "duckdb": duckdb.__version__, "sqlglot": sqlglot.__version__,
            "git_commit": git_head(), "max_repairs": MAX_REPAIRS,
            "guards": {name: asdict(make()) for name, make
                       in SETTINGS.items()}}
    if model is not None:
        meta["provider"] = type(model).__name__.removesuffix(
            "Model").lower()
        meta["model"] = getattr(model, "model", None)
    if args is not None:
        meta.update(max_turns=args.max_turns, tools=args.tools,
                    runs=args.runs)
    return meta


def git_head():
    """The commit the code was run at, or None. Only reads git."""
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"],
                              cwd=REPO_ROOT, capture_output=True,
                              text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def results_file(records, meta):
    """A results file: meta first, then totals, then every run."""
    return {"meta": meta, "totals": totals(records), "records": records}


def load_results(path):
    """(records, meta) from a results file, old or new."""
    data = json.loads(path.read_text(encoding="utf-8"))
    # Files saved before meta existed are a plain list of records.
    if isinstance(data, list):
        return data, None
    return data["records"], data.get("meta")


def rescore(path, db_path):
    """Judge a saved scorecard again with today's answers."""
    records, old_meta = load_results(path)
    by_id = {q.id: q for q in QUESTIONS}
    accepted = {}
    for record in records:
        question = by_id[record["id"]]
        if question.id not in accepted:
            accepted[question.id] = accepted_answers(question, db_path)
        answers = accepted[question.id]
        record["expected"] = answers[0][1]
        record["accepted"] = [{"kind": k, "value": v}
                              for k, v in answers]
        record["verdict"] = judge(answers, saved_result(record))
        # The saved SQL is enough to judge every block again.
        measure_guards(record, db_path)
    print_table(records)
    meta = run_meta()
    meta.update(rescored_from=path.name, original_meta=old_meta)
    out = path.with_name(f"{path.stem}_rescored.json")
    out.write_text(json.dumps(results_file(records, meta), indent=2),
                   encoding="utf-8")
    print(f"\nSaved {out}")
    return 0


def main(argv=None):
    args = parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    db_path = resolve_db_path(args.db)
    if not db_path.exists():
        print(f"No database at {db_path}. Run scripts/setup_kora.py.")
        return 1
    # If the right answers disagree with numbers.json, scoring is useless.
    problems = check_against_numbers(db_path)
    if problems:
        print("Truth SQL disagrees with ch01/numbers.json:")
        print("\n".join(f"  {problem}" for problem in problems))
        return 1
    if args.rescore:
        return rescore(Path(args.rescore), db_path)
    try:
        model = make_model(args.provider)
    except MissingSetting as error:
        print(error)
        return 1
    records = run_all(args, model, db_path)
    print_table(records)
    saved = save_results(results_file(records, run_meta(args, model)),
                         "scorecard")
    print(f"\nSaved {saved}")
    return 0


def run_all(args, model, db_path):
    """Every chosen question, run count and guard setting."""
    chosen = [q for q in QUESTIONS
              if args.level is None or q.level == args.level]
    accepted = {q.id: accepted_answers(q, db_path) for q in chosen}
    settings = ["off", "on"] if args.guards == "both" else [args.guards]
    records = []
    for setting in settings:
        for run in range(1, args.runs + 1):
            for question in chosen:
                records.append(score_one(
                    question, accepted[question.id], setting, run,
                    args, (model, db_path)))
    return records


if __name__ == "__main__":
    sys.exit(main())
