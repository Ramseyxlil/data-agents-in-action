"""Ask Kora's data agent one question, with or without its guards.

    python ch04/end/ask.py "What was North's revenue last quarter?" --trace
    python ch04/end/ask.py "..." --guards off --trace
    python ch04/end/ask.py "..." --no-repair --tools both

The agent runs as one service account that can read every table.
There is no sign-in, token or MCP server here.
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

# Python already looks in this folder, so agent.py and friends import
# by name. Add the repo root too, so the kora package can be found.
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(REPO_ROOT))

from agent import (  # noqa: E402
    TOOL_CHOICES,
    Guards,
    format_trace,
    result_to_dict,
    run_agent,
)
from answer import format_answer  # noqa: E402
from models import MissingSetting, make_model  # noqa: E402

from kora.config import resolve_db_path  # noqa: E402


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Ask Kora's data agent a question.")
    parser.add_argument("question", help="the question, in quotes")
    parser.add_argument("--provider", choices=["openai", "anthropic"],
                        help="overrides MODEL_PROVIDER in .env")
    parser.add_argument("--tools", choices=TOOL_CHOICES, default="sql",
                        help="raw SQL, the semantic model, or both")
    parser.add_argument("--guards", choices=["on", "off"], default="on",
                        help="off is the naive agent, with no guards")
    for name in ("linking", "checks", "repair", "failure-checks"):
        parser.add_argument(f"--no-{name}", action="store_true",
                            help=f"turn {name.replace('-', ' ')} off")
    parser.add_argument("--trace", action="store_true",
                        help="print every step the agent took")
    parser.add_argument("--db", help="path to the Kora database")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--json", action="store_true",
                        help="print the full result as JSON")
    return parser.parse_args(argv)


def guards_from(args):
    """The Guards the command line asked for."""
    if args.guards == "off":
        return Guards.off()
    return Guards(linking=not args.no_linking,
                  checks=not args.no_checks,
                  repair=not args.no_repair,
                  failure_checks=not args.no_failure_checks)


def main(argv=None):
    args = parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    db_path = resolve_db_path(args.db)
    if not db_path.exists():
        print(f"No database at {db_path}.")
        print("Build it first: python scripts/setup_kora.py")
        return 1
    try:
        model = make_model(args.provider)
    except MissingSetting as error:
        print(error)
        return 1

    result = run_agent(args.question, model, db_path, args.max_turns,
                       guards=guards_from(args), tools=args.tools)

    if args.json:
        print(json.dumps(result_to_dict(result), indent=2))
        return 0
    if args.trace:
        print(format_trace(result.trace), end="\n\n")
    if result.answer:
        print(format_answer(result.answer))
    else:
        print(f"No answer (stopped: {result.stopped_reason}). "
              f"{result.error or ''}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
