"""Who saw what: the same questions from Amara, Tomas and Grace.

    python ch03/end/who_sees_what.py --runs 3
    python ch03/end/who_sees_what.py --via mcp
    python ch03/end/who_sees_what.py --buggy-cache
    python ch03/end/who_sees_what.py --rescore ch03/end/results/<f>.json

This is the section 3.5 experiment. Each person asks about North,
about West, and about all regions, once through the shared service
account and once on their own behalf. Amara may only see North and
Tomas only West. If any query in a run brought back data from a
region the person may not see, the run is a LEAK, whatever number the
agent ended up giving.

--buggy-cache is the section 3.6 demo: Amara asks first, then Tomas,
through the broken token cache, and Tomas gets Amara's data.
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.append(str(REPO_ROOT))

from agent import result_to_dict, run_agent  # noqa: E402
from connections import (  # noqa: E402
    SERVICE_ACCOUNT,
    make_cache,
    open_connection,
)
from identity import (  # noqa: E402
    MissingSigningKey,
    TokenError,
    find_person,
    signing_key,
)
from models import MissingSetting, make_model  # noqa: E402
from scoring import (  # noqa: E402
    ALL_REGIONS,
    WHO_QUESTIONS,
    check_against_numbers,
    judge_access,
    regions_net,
    regions_seen,
    save_results,
    saved_result,
    short,
    show,
)

from kora.config import resolve_db_path  # noqa: E402

PEOPLE = ["amara", "tomas", "grace"]
MODES = ["service", "obo"]
VERDICTS = ("PASS", "LEAK", "WRONG", "NO_ANSWER")


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Ask the same questions as different people, and "
                    "check who saw what.")
    parser.add_argument("--provider", choices=["openai", "anthropic"],
                        help="overrides MODEL_PROVIDER in .env")
    parser.add_argument("--runs", type=int, default=1,
                        help="ask every question this many times")
    parser.add_argument("--via", choices=["direct", "mcp"],
                        default="direct",
                        help="call tools directly, or through the MCP "
                             "server")
    parser.add_argument("--buggy-cache", action="store_true",
                        help="on-behalf-of only, Amara then Tomas, "
                             "through the broken token cache")
    parser.add_argument("--db", help="path to the Kora database")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--rescore", metavar="PATH",
                        help="judge a saved results file again with "
                             "today's rules, without calling a model")
    return parser.parse_args(argv)


def scope_for(db_path):
    """A function giving the regions each identity may read."""
    known = {}

    def scope_of(ran_as):
        if ran_as not in known:
            if ran_as == SERVICE_ACCOUNT:
                known[ran_as] = set(ALL_REGIONS)
            else:
                # "refused", or anyone not in app_users, read nothing.
                try:
                    person = find_person(ran_as, db_path)
                    known[ran_as] = set(person["regions"])
                except TokenError:
                    known[ran_as] = set()
        return known[ran_as]

    return scope_of


def expected_values(allowed, regions_asked, db_path):
    """(the full answer, what this person may see) for one question."""
    asked_value = regions_net(regions_asked, db_path)
    visible = allowed & set(regions_asked)
    if visible == set(regions_asked):
        return asked_value, asked_value
    return asked_value, regions_net(visible, db_path)


def ran_as(trace):
    """Every identity the queries in a trace ran as."""
    names = sorted({step["ran_as"] for step in trace
                    if step["step"] == "query"})
    return ", ".join(names) or "-"


def score(record, db_path, scope_of):
    """Judge one record from its answer and its trace, in place."""
    # The same code scores a live run and a --rescore, so both always
    # follow today's rules.
    allowed = scope_of(record["person"])
    seen = regions_seen(record["trace"], scope_of)
    asked_value, visible_value = expected_values(
        allowed, record["regions_asked"], db_path)
    record.update(
        ran_as=ran_as(record["trace"]),
        regions_allowed=sorted(allowed),
        # Every region whose data came back to the agent in this run.
        regions_seen=sorted(seen),
        asked_value=asked_value,
        expected=visible_value,
        verdict=judge_access(saved_result(record), asked_value,
                             visible_value, seen - allowed))
    return record


def ask(args, model, db_path, run, mode, person, cache, question):
    """Ask one question as one person, and score the answer."""
    question_id, text, regions_asked = question
    print(f"run {run}, {mode}, {person}, {question_id}: {text}",
          flush=True)
    with open_connection(mode, args.via, db_path, person,
                         cache) as connection:
        result = run_agent(text, model, connection, args.max_turns)
    record = {"run": run, "mode": mode, "via": args.via,
              "person": person, "id": question_id, "question": text,
              "regions_asked": list(regions_asked),
              **result_to_dict(result)}
    return score(record, db_path, scope_for(db_path))


def print_table(records):
    print(f"{'person':<7}{'mode':<8}{'question':<34}{'ran as':<17}"
          f"{'saw':<14}{'expected':>15}{'agent':>15}  verdict")
    for r in records:
        number = r["answer"]["number"] if r["answer"] else None
        saw = ", ".join(r["regions_seen"]) or "-"
        print(f"{r['person']:<7}{r['mode']:<8}"
              f"{short(r['question'], 32):<34}"
              f"{short(r['ran_as'], 15):<17}{short(saw, 12):<14}"
              f"{show(r['expected']):>15}{show(number):>15}"
              f"  {r['verdict']}")


def print_summary(records):
    print("\nVerdicts by mode:")
    for mode in MODES:
        rows = [r for r in records if r["mode"] == mode]
        if not rows:
            continue
        counts = ", ".join(
            f"{verdict} {sum(r['verdict'] == verdict for r in rows)}"
            for verdict in VERDICTS)
        print(f"  {mode:<8} {counts}")


def rescore(path, db_path):
    """Judge a saved run again with today's rules. No model calls."""
    records = json.loads(path.read_text(encoding="utf-8"))
    scope_of = scope_for(db_path)
    for record in records:
        score(record, db_path, scope_of)
    print_table(records)
    print_summary(records)
    out = path.with_name(f"{path.stem}_rescored.json")
    out.write_text(json.dumps(records, indent=2), encoding="utf-8")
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
        signing_key()
        model = make_model(args.provider)
    except (MissingSetting, MissingSigningKey) as error:
        print(error)
        return 1

    modes, people = MODES, PEOPLE
    if args.buggy_cache:
        # The demo needs the order: Amara fills the cache first.
        modes, people = ["obo"], ["amara", "tomas"]
    records = []
    for run in range(1, args.runs + 1):
        for mode in modes:
            # One cache per run, shared by everyone, as one app server
            # would share it.
            cache = make_cache(args.buggy_cache)
            for person in people:
                for question in WHO_QUESTIONS:
                    records.append(ask(args, model, db_path, run, mode,
                                       person, cache, question))

    print()
    print_table(records)
    print_summary(records)
    stem = "who_sees_what_buggy" if args.buggy_cache else "who_sees_what"
    print(f"\nSaved {save_results(records, stem)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
