"""An MCP server for Kora's semantic model, over stdio.

    python ch03/end/mcp_server.py                  run as the service
                                                   account
    python ch03/end/mcp_server.py --require-token  every call must
                                                   carry a data token

It exposes one tool, query_semantic_model. Any MCP client can list it
and call it. The agent's client is mcp_tools.py, which starts this
file as a subprocess and talks to it over stdin and stdout.

Started on its own in a terminal, it sits and waits for a client, so
there is nothing to see. Press Ctrl+C to stop it.
"""

import argparse
import json
import sys
from pathlib import Path

import anyio
from dotenv import load_dotenv
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
# This file runs as its own process, so it sets up its own imports:
# its neighbours by name, and the repo root for the kora package.
sys.path.insert(0, str(HERE))
sys.path.append(str(REPO_ROOT))

from connections import (  # noqa: E402
    OnBehalfOfConnection,
    ServiceAccountConnection,
)
from identity import TokenError, signing_key  # noqa: E402
from semantic import load_model  # noqa: E402
from sources import (  # noqa: E402
    SEMANTIC_TOOL_NAME,
    empty_result,
    semantic_tool,
)

from kora.config import resolve_db_path  # noqa: E402

# Keys in the _meta field of a call and its result. _meta travels
# with the request, like a header, outside the tool's arguments. So
# the token is never part of the schema the model sees.
TOKEN_META_KEY = "kora/data_token"
RAN_AS_META_KEY = "kora/ran_as"
SQL_META_KEY = "kora/sql"
PARAMS_META_KEY = "kora/params"


# Listing 3.4: the MCP server's tool, with or without a token
def query_semantic_model(arguments, data_token, require_token, db_path):
    """Answer one call. Returns (result, ran_as, trace step)."""
    if not require_token:
        # The gap from section 3.3: this server has no idea who is
        # asking. Any token that comes along is ignored, and every
        # call runs as the service account, with every region.
        connection = ServiceAccountConnection(
            db_path, offer=(SEMANTIC_TOOL_NAME,))
    elif not data_token:
        return (empty_result("Refused: this server needs a data token "
                             "with every call, and none was sent."),
                None, None)
    else:
        try:
            connection = OnBehalfOfConnection(data_token, db_path)
        except TokenError as error:
            return empty_result(f"Refused: {error}"), None, None
    trace = []
    result = connection.run(SEMANTIC_TOOL_NAME, arguments, trace)
    return result, connection.who, trace[0]


def build_server(db_path, require_token):
    """The MCP server, with its list and call handlers."""
    tool = semantic_tool(load_model())

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[types.Tool(
            name=tool["name"], description=tool["description"],
            input_schema=tool["parameters"])])

    async def call_tool(ctx, params):
        if params.name != tool["name"]:
            return text_result(empty_result(
                f"There is no tool called {params.name}."), True)
        token = (ctx.meta or {}).get(TOKEN_META_KEY)
        result, ran_as, step = query_semantic_model(
            dict(params.arguments or {}), token, require_token,
            db_path)
        if ran_as is None:
            return text_result(result, True)
        # Tell the client who the query ran as and what SQL it ran,
        # so its trace shows the server's view, not a guess.
        meta = {RAN_AS_META_KEY: ran_as, SQL_META_KEY: step["sql"],
                PARAMS_META_KEY: step["params"]}
        return text_result(result, False, meta)

    return Server("kora-semantic-model", on_list_tools=list_tools,
                  on_call_tool=call_tool)


def text_result(result, is_error, meta=None):
    """A result dict as MCP tool output: one block of JSON text."""
    return types.CallToolResult(
        content=[types.TextContent(type="text",
                                   text=json.dumps(result))],
        is_error=is_error, meta=meta)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Serve Kora's semantic model over MCP (stdio).")
    parser.add_argument("--require-token", action="store_true",
                        help="refuse any call without a valid data "
                             "token, and answer as that person")
    parser.add_argument("--db", help="path to the Kora database")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    db_path = resolve_db_path(args.db)
    # stdout carries the MCP messages, so problems go to stderr.
    if not db_path.exists():
        print(f"No database at {db_path}.", file=sys.stderr)
        return 1
    if args.require_token:
        signing_key()      # fail now, not on the first call
    server = build_server(db_path, args.require_token)

    async def serve():
        async with stdio_server() as (read, write):
            await server.run(read, write,
                             server.create_initialization_options())

    anyio.run(serve)
    return 0


if __name__ == "__main__":
    sys.exit(main())
