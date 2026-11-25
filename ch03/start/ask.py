"""Ask Kora's data agent one question, as one of Kora's people.

    python ch03/end/ask.py "What was North's revenue last quarter?"
    python ch03/end/ask.py --as tomas --mode obo --trace \\
        "What was North's revenue last quarter?"
    python ch03/end/ask.py --as tomas --mode obo --via mcp \\
        "What was North's revenue last quarter?"

--mode service (the default) runs every query as one shared service
account, whoever asks. --mode obo signs the person in and runs every
query on their behalf, so they only see their own regions.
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

from agent import format_trace, result_to_dict, run_agent  # noqa: E402
from answer import format_answer  # noqa: E402
from connections import make_cache, open_connection  # noqa: E402
from identity import MissingSigningKey, TokenError, sign_in  # noqa: E402
from models import MissingSetting, make_model  # noqa: E402

from kora.config import resolve_db_path  # noqa: E402

PEOPLE = ["amara", "tomas", "grace", "dayo"]


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Ask Kora's data agent a question.")
    parser.add_argument("question", help="the question, in quotes")
    parser.add_argument("--as", dest="person", choices=PEOPLE,
                        help="who is asking (default: nobody signed "
                             "in, so the service account)")
    parser.add_argument("--mode", choices=["service", "obo"],
                        default="service",
                        help="run queries as the service account, or "
                             "on behalf of the person (needs --as)")
    parser.add_argument("--via", choices=["direct", "mcp"],
                        default="direct",
                        help="call tools directly, or through the MCP "
                             "server")
    parser.add_argument("--buggy-cache", action="store_true",
                        help="use the broken token cache, already "
                             "holding a token from someone who asked "
                             "a moment earlier")
    parser.add_argument("--provider", choices=["openai", "anthropic"],
                        help="overrides MODEL_PROVIDER in .env")
    parser.add_argument("--trace", action="store_true",
                        help="print every step, and who each query "
                             "ran as")
    parser.add_argument("--db", help="path to the Kora database")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--json", action="store_true",
                        help="print the full result as JSON")
    args = parser.parse_args(argv)
    if args.mode == "obo" and not args.person:
        parser.error("--mode obo needs --as, to say who is asking")
    return args


def warm_cache(cache, person, db_path):
    """Put someone else's token in the cache, as a busy app would."""
    # One process runs one question, so a cache can't hold anyone
    # else's token yet. In a real app it would: someone asked a moment
    # before you. This puts that earlier person's token in first.
    earlier = "tomas" if person == "amara" else "amara"
    cache.get_or_exchange(sign_in(earlier, db_path))
    print(f"(--buggy-cache: {earlier.title()} asked a moment ago, so "
          f"the cache already holds a token.)\n")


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
        cache = make_cache(args.buggy_cache)
        if args.buggy_cache and args.mode == "obo":
            warm_cache(cache, args.person, db_path)
        with open_connection(args.mode, args.via, db_path,
                             args.person, cache) as connection:
            result = run_agent(args.question, model, connection,
                               args.max_turns)
    except (MissingSetting, MissingSigningKey, TokenError) as error:
        print(error)
        return 1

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
