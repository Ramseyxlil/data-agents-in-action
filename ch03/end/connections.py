"""Who a query runs as: one shared service account, or the person.

A connection decides three things: which tools the agent is offered,
which regions those tools may return, and whose name goes in the
trace next to every query. The agent loop never looks inside. It asks
the connection for tools and hands it tool calls.
"""

import time
from contextlib import contextmanager

from identity import (
    DATA_AUDIENCE,
    DATA_SCOPE,
    TokenError,
    sign_in,
    verify,
)
from semantic import MODEL_PATH
from sources import SemanticModelSource, WarehouseSource
from token_cache import NaiveTokenCache, TokenCache
from tools import to_json

SERVICE_ACCOUNT = "service-account"

# How many result rows the trace keeps for each query.
TRACE_ROWS = 20


def log_query(trace, tool, ran_as, arguments, sql, params, result,
              seconds):
    """Record one query, who it ran as, and what came back."""
    # The token itself is never logged. The trace records whose name
    # the query ran under, which is what an auditor asks about.
    trace.append({"step": "query", "tool": tool, "ran_as": ran_as,
                  "arguments": arguments, "sql": sql,
                  "params": [to_json(p) for p in params or []]})
    trace.append({"step": "result",
                  "row_count": result["row_count"],
                  "truncated": result["truncated"],
                  "error": result["error"],
                  "columns": result["columns"],
                  "rows": result["rows"][:TRACE_ROWS],
                  "seconds": round(seconds, 2)})


class Connection:
    """A set of data sources, run as one identity."""

    def __init__(self, sources, who, allowed_regions=None, person=None):
        self.sources = {source.name: source for source in sources}
        self.who = who
        self.allowed_regions = allowed_regions
        self.person = person

    def tools(self):
        """The tool schemas the model is offered."""
        return [source.tool for source in self.sources.values()]

    def prompt_notes(self):
        """Lines for the system prompt about the tools and the person."""
        notes = [source.prompt_note()
                 for source in self.sources.values()]
        if self.person:
            notes.append(scope_note(self.person))
        return notes

    def run(self, name, arguments, trace):
        """Run one tool call as this connection's identity."""
        started = time.perf_counter()
        result, sql, params = self.sources[name].call(arguments)
        log_query(trace, name, self.who, arguments, sql, params, result,
                  time.perf_counter() - started)
        return result

    def close(self):
        """Nothing to close for a direct connection."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def scope_note(person):
    """Tell the model whose data it is reading. Information only."""
    # This line does NOT enforce anything. The region rule is applied
    # inside the semantic model, from the verified token. If the model
    # ignored this note, it still couldn't see another region. The
    # note is here so the answer can say what it covers.
    regions = ", ".join(person["regions"])
    return (f"You are answering for {person['name']} "
            f"({person['role']}). The data tools only return data for "
            f"these regions: {regions}. Say so if a question asks "
            f"about more.")


# Listing 3.3: one shared service account
class ServiceAccountConnection(Connection):
    """One shared account for everyone. Sees every region."""

    def __init__(self, db_path, offer=("run_sql", "query_semantic_model"),
                 model_path=MODEL_PATH):
        # No person and no region rule. Amara, Tomas and Grace all
        # look the same from here, which is the problem 3.5 shows.
        sources = []
        if "run_sql" in offer:
            sources.append(WarehouseSource(db_path))
        if "query_semantic_model" in offer:
            sources.append(SemanticModelSource(db_path, None,
                                               model_path))
        super().__init__(sources, SERVICE_ACCOUNT)


# Listing 3.9: querying as the person asking
class OnBehalfOfConnection(Connection):
    """Queries run as the person in a verified data token."""

    def __init__(self, data_token, db_path, model_path=MODEL_PATH,
                 now=None):
        # Check the token before anything else. A missing, expired or
        # wrong-audience token stops here, before any query runs.
        claims = verify(data_token, DATA_AUDIENCE, now)
        if DATA_SCOPE not in str(claims.get("scope", "")).split():
            raise TokenError(f"missing scope: token does not allow "
                             f"{DATA_SCOPE}")
        regions = frozenset(claims["regions"])
        # Only the semantic model. Raw SQL could read any table, and
        # there is no region rule to add to SQL the model wrote.
        source = SemanticModelSource(db_path, regions, model_path)
        super().__init__([source], claims["sub"], regions, claims)


@contextmanager
def open_connection(mode, via, db_path, person=None, cache=None):
    """Sign in if needed and open the connection ask.py asked for."""
    data_token = None
    if mode == "obo":
        if person is None:
            raise ValueError("On-behalf-of mode needs a person (--as).")
        sign_in_token = sign_in(person, db_path)
        cache = cache if cache is not None else TokenCache()
        data_token = cache.get_or_exchange(sign_in_token)
    if via == "mcp":
        # Imported here so the direct path never needs the mcp package.
        from mcp_tools import McpConnection
        connection = McpConnection(db_path, data_token,
                                   require_token=(mode == "obo"))
    elif mode == "obo":
        connection = OnBehalfOfConnection(data_token, db_path)
    else:
        connection = ServiceAccountConnection(db_path)
    try:
        yield connection
    finally:
        connection.close()


def make_cache(buggy):
    """The broken cache for the 3.6 demo, or the fixed one."""
    return NaiveTokenCache() if buggy else TokenCache()
