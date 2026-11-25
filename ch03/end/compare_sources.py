"""Raw SQL or the semantic model: the same hard questions, two ways.

    python ch03/end/compare_sources.py --runs 3
    python ch03/end/compare_sources.py --runs 3 --via mcp
    python ch03/end/compare_sources.py --rescore ch03/end/results/<f>.json

This is the section 3.4 experiment. Each chapter 2 hard question the
semantic model covers is asked twice, as the service account: once
with only the run_sql tool, once with only query_semantic_model. The
scoring is chapter 2's: money to the cent, percents within 0.05
points and with the right sign.

--via mcp sends the semantic model questions through the MCP server.
The raw SQL side always runs directly.
"""

import argparse
import json
import sys
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.append(str(REPO_ROOT))

from agent import result_to_dict, run_agent  # noqa: E402
from connections import ServiceAccountConnection  # noqa: E402
from models import MissingSetting, make_model  # noqa: E402
from scoring import (  # noqa: E402
    HARD_QUESTIONS,
    accepted_answers,
    check_against_numbers,
    judge,
    save_results,
    saved_result,
    short,
    show,
)

from kora.config import resolve_db_path  # noqa: E402

SOURCES = ["raw_sql", "semantic"]


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Ask the hard questions with raw SQL, then with "
                    "the semantic model.")
    parser.add_argument("--provider", choices=["openai", "anthropic"],
                        help="overrides MODEL_PROVIDER in .env")
    parser.add_argument("--runs", type=int, default=1,
                        help="ask every question this many times")
    parser.add_argument("--via", choices=["direct", "mcp"],
                        default="direct",
                        help="semantic model directly, or through the "
                             "MCP server")
    parser.add_argument("--db", help="path to the Kora database")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--rescore", metavar="PATH",
                        help="judge a saved results file again with "
                             "today's answers, without calling a model")
    return parser.parse_args(argv)


@contextmanager
def connect(source, via, db_path):
    """A service account connection offering one kind of tool."""
    if source == "raw_sql":
        connection = ServiceAccountConnection(db_path, offer=("run_sql",))
    elif via == "mcp":
        from mcp_tools import McpConnection
        connection = McpConnection(db_path)
    else:
        connection = ServiceAccountConnection(
            db_path, offer=("query_semantic_model",))
    try:
        yield connection
    finally:
        connection.close()


def print_table(records, runs):
    print(f"{'id':<4}{'run':<5}{'question':<42}{'expected':>15}"
          f"{'raw SQL':>15}{'semantic':>15}")
    for run in range(1, runs + 1):
        for question in HARD_QUESTIONS:
            pair = {r["source"]: r for r in records
                    if r["id"] == question.id and r["run"] == run}
            if not pair:
                continue
            cells = []
            for source in SOURCES:
                # A saved file may hold only one side. Leave a gap.
                record = pair.get(source)
                if record is None:
                    cells.append("")
                    continue
                number = (record["answer"]["number"]
                          if record["answer"] else None)
                mark = "" if record["verdict"] == "PASS" else " x"
                cells.append(f"{show(number)}{mark}")
            expected = next(iter(pair.values()))["expected"]
            print(f"{question.id:<4}{run:<5}"
                  f"{short(question.question, 40):<42}"
                  f"{show(expected):>15}"
                  f"{cells[0]:>15}{cells[1]:>15}")
    print("(x marks an answer that did not pass)")


def print_summary(records):
    print("\nPasses by source:")
    for source in SOURCES:
        rows = [r for r in records if r["source"] == source]
        passed = sum(r["verdict"] == "PASS" for r in rows)
        print(f"  {source:<9} {passed}/{len(rows)}")


def rescore(path, db_path):
    """Judge a saved run again with today's answers. No model calls.

    When only the right answers change (h4 also takes the dollar
    change now), rescoring the saved answers is the fair comparison:
    same answers, new rules.
    """
    records = json.loads(path.read_text(encoding="utf-8"))
    by_id = {q.id: q for q in HARD_QUESTIONS}
    accepted, rescored = {}, []
    for record in records:
        question = by_id.get(record["id"])
        if question is None:
            print(f"Skipping {record['id']}: no such question any more.")
            continue
        if question.id not in accepted:
            accepted[question.id] = accepted_answers(question, db_path)
        answers = accepted[question.id]
        record["expected"] = answers[0][1]
        record["accepted"] = [{"kind": kind, "value": value}
                              for kind, value in answers]
        record["verdict"] = judge(answers, saved_result(record))
        rescored.append(record)

    runs = max((r["run"] for r in rescored), default=0)
    print_table(rescored, runs)
    print_summary(rescored)
    out = path.with_name(f"{path.stem}_rescored.json")
    out.write_text(json.dumps(rescored, indent=2), encoding="utf-8")
    print(f"\nSaved {out}")
    return 0


def main(argv=None):
    args = parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    db_path = resolve_db_path(args.db)
    if not db_path.exists():
        print(f"No database at {db_path}. Run scripts/setup_kora.py.")
        return 1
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

    accepted = {q.id: accepted_answers(q, db_path)
                for q in HARD_QUESTIONS}
    records = []
    for run in range(1, args.runs + 1):
        for source in SOURCES:
            with connect(source, args.via, db_path) as connection:
                for q in HARD_QUESTIONS:
                    print(f"run {run}, {source}, {q.id}: {q.question}",
                          flush=True)
                    result = run_agent(q.question, model, connection,
                                       args.max_turns)
                    records.append({
                        "run": run, "source": source, "via": args.via,
                        "id": q.id, "question": q.question,
                        "why_hard": q.why_hard,
                        "expected": accepted[q.id][0][1],
                        "accepted": [{"kind": kind, "value": value}
                                     for kind, value in accepted[q.id]],
                        "verdict": judge(accepted[q.id], result),
                        **result_to_dict(result)})

    print()
    print_table(records, args.runs)
    print_summary(records)
    print(f"\nSaved {save_results(records, 'compare_sources')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
