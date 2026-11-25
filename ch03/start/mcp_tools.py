"""The MCP client: tools from a server become ordinary agent tools.

McpConnection has the same methods as the connections in
connections.py (tools, prompt_notes, run, close), so the agent loop
can't tell a local tool from one served over MCP.

The MCP SDK is async and the agent loop is not. An anyio "blocking
portal" runs the async session on a background thread, and each
method waits for its answer there.
"""

import json
import os
import sys
import time
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from anyio.from_thread import start_blocking_portal
from connections import log_query, scope_note
from identity import read_claims
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.stdio import get_default_environment
from mcp_server import (
    PARAMS_META_KEY,
    RAN_AS_META_KEY,
    SQL_META_KEY,
    TOKEN_META_KEY,
)
from sources import SEMANTIC_NOTE, SEMANTIC_TOOL_NAME, empty_result

SERVER = Path(__file__).resolve().parent / "mcp_server.py"


def server_params(db_path, require_token):
    """How to start mcp_server.py as a subprocess."""
    args = [str(SERVER), "--db", str(db_path)]
    if require_token:
        args.append("--require-token")
    # The SDK passes the server only a few safe environment variables,
    # so your API keys don't leak into every tool server you start.
    # This server checks token signatures, so it needs one more.
    env = get_default_environment()
    if os.getenv("KORA_SIGNING_KEY"):
        env["KORA_SIGNING_KEY"] = os.environ["KORA_SIGNING_KEY"]
    return StdioServerParameters(command=sys.executable, args=args,
                                 env=env)


@asynccontextmanager
async def open_session(params):
    """Start the server and open an MCP session with it."""
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def to_agent_tool(tool):
    """An MCP tool to the neutral schema our models understand."""
    return {"name": tool.name, "description": tool.description or "",
            "parameters": dict(tool.input_schema)}


def parse_reply(reply):
    """An MCP call result back to the chapter 2 result shape."""
    text = "".join(block.text for block in reply.content
                   if block.type == "text")
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        return empty_result(text or "The server sent no result.")
    if not isinstance(result, dict) or "rows" not in result:
        return empty_result(f"Unexpected reply from server: {text}")
    return result


class McpConnection:
    """Tools served by mcp_server.py, called over stdio."""

    def __init__(self, db_path, data_token=None, require_token=False,
                 params=None):
        self.data_token = data_token
        # Read for the prompt's scope note only. The server is the one
        # that verifies the token and applies the region rule.
        self.person = read_claims(data_token) if data_token else None
        params = params or server_params(db_path, require_token)
        self._portal_cm = start_blocking_portal()
        self._portal = self._portal_cm.__enter__()
        try:
            self._session_cm = self._portal.wrap_async_context_manager(
                open_session(params))
            self.session = self._session_cm.__enter__()
            listed = self._portal.call(self.session.list_tools)
        except BaseException:
            self._portal_cm.__exit__(*sys.exc_info())
            raise
        self._tools = [to_agent_tool(tool) for tool in listed.tools]

    def tools(self):
        """The server's tools, in the agent's neutral format."""
        return self._tools

    def prompt_notes(self):
        """Lines for the system prompt about the tools and the person."""
        notes = [SEMANTIC_NOTE if tool["name"] == SEMANTIC_TOOL_NAME
                 else f"{tool['name']} comes from an MCP server."
                 for tool in self._tools]
        if self.person:
            notes.append(scope_note(self.person))
        return notes

    # Listing 3.5: calling a tool over MCP, token added by our code
    def run(self, name, arguments, trace):
        """Call one tool on the server and log who it ran as."""
        # Our code adds the token to every call, outside the arguments.
        # The model only ever writes the arguments, so it can never
        # choose, change or even see whose data it is reading.
        meta = ({TOKEN_META_KEY: self.data_token}
                if self.data_token else None)
        call = partial(self.session.call_tool, name, arguments,
                       meta=meta)
        started = time.perf_counter()
        reply = self._portal.call(call)
        result = parse_reply(reply)
        server_meta = reply.meta or {}
        ran_as = server_meta.get(RAN_AS_META_KEY) or "refused"
        log_query(trace, name, ran_as, arguments,
                  server_meta.get(SQL_META_KEY),
                  server_meta.get(PARAMS_META_KEY), result,
                  time.perf_counter() - started)
        return result

    def close(self):
        """Stop the server and the background thread."""
        try:
            self._session_cm.__exit__(None, None, None)
        finally:
            self._portal_cm.__exit__(None, None, None)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
