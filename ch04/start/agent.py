"""The agent loop, written by hand, with guards around every query.

Ask the model. If it asks for a tool, run the tool and send back the
result. Repeat until it calls final_answer or runs out of turns.

Guards decide what happens around each query: which tables the model
sees, what is checked before a query runs, where it runs, what hint
comes back when it fails, and what is checked after it succeeds. With
every guard off, the agent behaves exactly as the naive one did.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from answer import ANSWER_TOOL, Answer
from pydantic import ValidationError
from repair import MAX_REPAIRS, SAME_QUERY, hint_for, uses_a_try
from sandbox import empty_result
from schema_linking import build_index, link, schema_text
from sources import SEMANTIC_NOTE, SEMANTIC_TOOL_NAME, SemanticModelSource
from tools import RUN_SQL_TOOL, describe_schema, guarded_run_sql, run_sql

try:
    # Kora's "today" lives in the repo's config. If the kora package
    # isn't on the path, fall back to the same date.
    from kora.config import AS_OF
except ImportError:
    AS_OF = date(2026, 8, 10)

# Deliberately naive: the schema and the date, nothing else. No
# business definitions, no calendar rules. The guards make queries
# safer and easier to fix. They don't teach the model what revenue
# means.
SYSTEM_PROMPT_TEMPLATE = """\
You are a data assistant for Kora, a retailer. You answer questions
about Kora's business from its DuckDB database.

Today is {weekday} {today}.

The database has these tables:
{schema}

Rules:
- Use the run_sql tool to get every fact. Never guess a number.
- Write DuckDB SQL using only the tables and columns listed above.
- If a query fails, read the error, fix the query and try again.
- When you have the answer, call final_answer. Put the headline
  number in "number" and list anything you assumed in "assumptions".
"""

# Used when the semantic model is offered too. Its own descriptions
# carry the business meaning, not this prompt.
TOOLS_PROMPT_TEMPLATE = """\
You are a data assistant for Kora, a retailer. You answer questions
about Kora's business with the data tools you are given.

Today is {weekday} {today}.

{tool_notes}

Rules:
- Use your data tools to get every fact. Never guess a number.
- If a tool returns an error, read it, fix your request and try again.
- When you have the answer, call final_answer. Put the headline
  number in "number" and list anything you assumed in "assumptions".
"""

SQL_NOTE = ("run_sql queries Kora's DuckDB database directly. Write "
            "DuckDB SQL using only these tables and columns:\n")

NUDGE = "Please call final_answer with your answer."
TOOL_CHOICES = ("sql", "semantic", "both")

# How many result rows the trace keeps, and how many --trace prints.
TRACE_ROWS = 20
PRINT_ROWS = 10


# Listing 4.18: switching guards on and off
@dataclass
class Guards:
    """Which guards are on. Guards.off() is the naive agent."""

    linking: bool = True
    checks: bool = True
    sandbox: bool = True
    repair: bool = True
    failure_checks: bool = True
    max_repairs: int = MAX_REPAIRS

    @classmethod
    def off(cls):
        """Every guard off: the agent as it was before guards."""
        return cls(linking=False, checks=False, sandbox=False,
                   repair=False, failure_checks=False)

    def any_on(self):
        """True if at least one guard is on."""
        return any([self.linking, self.checks, self.sandbox,
                    self.repair, self.failure_checks])


@dataclass
class AgentResult:
    answer: Answer | None = None
    trace: list = field(default_factory=list)
    turns: int = 0
    stopped_reason: str = "error"
    usage: dict = field(default_factory=dict)
    error: str | None = None
    repairs: int = 0
    blocked: int = 0


@dataclass
class Session:
    """What every tool call in one question shares."""

    question: str
    db_path: object
    guards: Guards
    index: dict | None = None
    semantic: SemanticModelSource | None = None
    tool_names: tuple = ()
    # The last repair step, waiting for the SQL the model tries next.
    pending: dict | None = None
    # SQL that failed, and (sql, hint) pairs already shown, so the
    # model never gets the same hint twice for the same query.
    failed: set = field(default_factory=set)
    shown: set = field(default_factory=set)


@lru_cache(maxsize=4)
def index_for(db_path):
    """The schema index for a database, built once per run."""
    return build_index(db_path)


def build_system_prompt(db_path, as_of=None, schema=None, tools="sql"):
    """Fill the template with today's date and the schema or tools."""
    today = as_of or AS_OF
    schema = schema or describe_schema(db_path)
    dated = {"weekday": today.strftime("%A"), "today": today.isoformat()}
    if tools == "sql":
        return SYSTEM_PROMPT_TEMPLATE.format(schema=schema, **dated)
    notes = [SQL_NOTE + schema] if tools == "both" else []
    notes.append(SEMANTIC_NOTE)
    return TOOLS_PROMPT_TEMPLATE.format(tool_notes="\n\n".join(notes),
                                        **dated)


def start_session(question, db_path, guards, tools, trace):
    """Build the index, link the schema and pick the tools."""
    session = Session(question, db_path, guards)
    needs_index = guards.linking or guards.checks or guards.repair \
        or guards.failure_checks
    if needs_index:
        session.index = index_for(str(db_path))
    schema = None
    if guards.linking and tools != "semantic":
        linked = link(question, session.index)
        trace.append({"step": "linking", "tables": linked["tables"]})
        schema = schema_text(linked)
    offered = [] if tools == "semantic" else [RUN_SQL_TOOL]
    if tools in ("semantic", "both"):
        session.semantic = SemanticModelSource(db_path)
        offered.append(session.semantic.tool)
    session.tool_names = tuple(tool["name"] for tool in offered)
    return session, schema, offered + [ANSWER_TOOL]


def run_agent(question, model, db_path, max_turns=6, as_of=None,
              guards=None, tools="sql"):
    """Answer one question: ask the model, run its tools, repeat."""
    result = AgentResult()
    guards = Guards() if guards is None else guards
    session, schema, offered = start_session(
        question, db_path, guards, tools, result.trace)
    system = build_system_prompt(db_path, as_of, schema, tools)
    messages = [{"role": "user", "content": question}]
    nudged = False

    for turn in range(1, max_turns + 1):
        result.turns = turn
        reply = call_model(model, system, messages, offered, result)
        if reply is None:
            return result                    # the model call failed
        messages.append(assistant_message(reply))
        if not reply.tool_calls:             # plain text, no tool
            if nudged:
                result.error = "The model never called final_answer."
                return result
            nudged = True
            messages.append({"role": "user", "content": NUDGE})
            result.trace.append({"step": "nudge"})
            continue
        if run_tool_calls(reply.tool_calls, session, result, messages):
            return result                    # answered, or out of tries

    result.stopped_reason = "max_turns"
    return result


def run_tool_calls(calls, session, result, messages):
    """Run each tool call in turn. True once the agent should stop."""
    for call in calls:
        answer, output = handle_tool_call(call, session, result)
        if answer is not None or result.stopped_reason != "error":
            result.answer = answer
            return True
        messages.append({"role": "tool", "tool_call_id": call.id,
                         "content": output})
    return False


def call_model(model, system, messages, tools, result):
    """Call the model once, recording time, tokens and any failure."""
    started = time.perf_counter()
    try:
        reply = model.complete(system, messages, tools)
    except Exception as error:
        # A network or API failure ends this question, not the program.
        result.error = f"{type(error).__name__}: {error}"
        result.trace.append({"step": "model_error",
                             "error": result.error})
        return None
    for key, count in reply.usage.items():
        result.usage[key] = result.usage.get(key, 0) + count
    result.trace.append({
        "step": "model", "text": reply.text,
        "tools": [call.name for call in reply.tool_calls],
        "seconds": round(time.perf_counter() - started, 2)})
    return reply


def assistant_message(reply):
    """The model's reply in our neutral message format."""
    calls = [{"id": c.id, "name": c.name, "arguments": c.arguments}
             for c in reply.tool_calls]
    return {"role": "assistant", "content": reply.text,
            "tool_calls": calls}


def handle_tool_call(call, session, result):
    """Run one tool call. Returns (answer, None) or (None, output)."""
    if call.name == "run_sql" and call.name in session.tool_names:
        return None, use_run_sql(call.arguments, session, result)
    if call.name == SEMANTIC_TOOL_NAME and session.semantic:
        return None, use_semantic(call.arguments, session, result.trace)
    if call.name == "final_answer":
        try:
            answer = Answer.model_validate(call.arguments)
        except ValidationError as error:
            # Send the problem back so the model can fix its answer.
            result.trace.append({"step": "answer_rejected",
                                 "error": str(error)})
            return None, f"final_answer was not valid: {error}"
        result.stopped_reason = "answered"
        return answer, None
    result.trace.append({"step": "unknown_tool", "tool": call.name})
    return None, f"There is no tool called {call.name}."


def use_run_sql(arguments, session, result):
    """Run the model's SQL, record it in the trace, return JSON text."""
    sql, trace = arguments.get("sql"), result.trace
    if session.pending is not None:
        session.pending["new_sql"] = sql     # the repair's next try
        session.pending = None
    trace.append({"step": "run_sql", "sql": sql})
    started = time.perf_counter()
    if not isinstance(sql, str):
        output = empty_result("run_sql needs a string argument sql.")
    elif session.guards.any_on():
        output = guarded_run_sql(sql, session.db_path, session.guards,
                                 session.index, session.question, trace)
        result.blocked += trace[-1]["step"] == "blocked"
    else:
        output = run_sql(sql, session.db_path)
    record_result(output, trace, started)
    if session.guards.repair and isinstance(sql, str):
        offer_repair(sql, output, session, result)
    return json.dumps(output)


def record_result(output, trace, started):
    """Keep what the model actually saw, so a reader can check it."""
    # 20 rows is enough to judge an answer, and keeps saved results
    # small.
    trace.append({"step": "sql_result",
                  "row_count": output["row_count"],
                  "truncated": output["truncated"],
                  "error": output["error"],
                  "columns": output["columns"],
                  "rows": output["rows"][:TRACE_ROWS],
                  "seconds": round(time.perf_counter() - started, 2)})


def found_nothing(output):
    """True for no rows, or one row of only zeros and NULLs."""
    # COUNT(*) and SUM over no matching rows still return one row,
    # holding 0 or NULL. To the model that looks like an answer.
    rows = output["rows"]
    return not rows or (len(rows) == 1
                        and all(value in (0, None) for value in rows[0]))


# Listing 4.11: repair tries and their limit
def offer_repair(sql, output, session, result):
    """Add a hint to a failed or empty result; count certain mistakes."""
    failed = output["error"] is not None
    if not failed and not found_nothing(output):
        return
    hint, costs_a_try = choose_hint(sql, output["error"], session)
    if hint:
        output["hint"] = hint
    if not costs_a_try:
        # No rows may be the right answer. The hint goes back, but no
        # try is used up: max_turns still bounds the loop.
        if hint:
            result.trace.append({"step": "hint", "hint": hint})
        return
    if result.repairs >= session.guards.max_repairs:
        # Each try costs a model call. Past the limit, stop rather
        # than let the model guess its way to an answer.
        output.pop("hint", None)
        result.stopped_reason = "repair_limit"
        result.trace.append({"step": "repair_limit", "error":
                             f"Stopped after {result.repairs} tries."})
        return
    result.repairs += 1
    session.pending = {"step": "repair", "try": result.repairs,
                       "error": output["error"] or "no rows",
                       "hint": hint, "new_sql": None}
    result.trace.append(session.pending)


def choose_hint(sql, error, session):
    """(hint or None, whether it costs a try) for one result."""
    if error is not None and sql in session.failed:
        # The model trusted our last message and sent the same SQL.
        # Say so plainly instead of repeating the hint.
        return SAME_QUERY, True
    if error is not None:
        session.failed.add(sql)
    hint = hint_for(error, sql, session.index)
    costs_a_try = uses_a_try(error, sql, session.index)
    if (sql, hint) in session.shown:
        hint = None                  # never the same hint twice
    elif hint:
        session.shown.add((sql, hint))
    return hint, costs_a_try


def use_semantic(arguments, session, trace):
    """Answer from the semantic model and record it in the trace."""
    started = time.perf_counter()
    output, sql, params = session.semantic.call(arguments)
    trace.append({"step": "semantic", "arguments": arguments,
                  "sql": sql, "params": params})
    record_result(output, trace, started)
    return json.dumps(output)


def format_trace(trace):
    """Turn a trace into readable lines for the terminal."""
    lines = []
    for step in trace:
        kind = step["step"]
        if kind in FORMATTERS:
            lines += FORMATTERS[kind](step)
        else:
            detail = step.get("error") or step.get("tool") or ""
            lines.append(f"[{kind}] {detail}".rstrip())
    return "\n".join(lines)


def format_model(step):
    """A model step: what it asked for and what it said."""
    asked = ", ".join(step["tools"]) or "no tool"
    lines = [f"[model {step['seconds']}s] asks for {asked}"]
    if step["text"]:
        lines.append(f"    says: {step['text'].strip()}")
    return lines


def format_sql(step):
    """The SQL the model sent, indented."""
    sql = step["sql"] or "(no sql given)"
    return ["  run_sql:"] + [f"      {line}" for line in sql.splitlines()]


def format_result(step):
    """A result: its error, or its row count and first rows."""
    if step["error"]:
        return [f"  -> error: {step['error']}"]
    cut = " (truncated)" if step["truncated"] else ""
    return ([f"  -> {step['row_count']} rows{cut} in {step['seconds']}s"]
            + format_rows(step))


def format_linking(step):
    """Which tables schema linking picked, and why."""
    lines = ["[linking] tables shown to the model:"]
    lines += [f"    {table}: {why}"
              for table, why in step["tables"].items()]
    return lines


def format_repair(step):
    """One repair try and the hint sent back with the error."""
    hint = step["hint"] or "(no hint, only the error)"
    return [f"  [repair try {step['try']}] hint: {hint}"]


def format_hint(step):
    """A hint for an empty result that cost no repair try."""
    return [f"  [hint, no try used] {step['hint']}"]


def format_semantic(step):
    """A semantic model request and the SQL it compiled to."""
    sql = step["sql"] or "(no SQL was run)"
    lines = [f"  {SEMANTIC_TOOL_NAME}: {json.dumps(step['arguments'])}"]
    return lines + [f"      {line}" for line in sql.splitlines()]


FORMATTERS = {
    "model": format_model, "run_sql": format_sql,
    "sql_result": format_result, "linking": format_linking,
    "repair": format_repair, "semantic": format_semantic,
    "hint": format_hint,
    "blocked": lambda step: ["  -> blocked by the checks, not run"],
    "warnings": lambda step: [f"  -> warning: {w}"
                              for w in step["warnings"]],
}


def format_rows(step, limit=PRINT_ROWS):
    """The column names and first rows of a SQL result, as lines."""
    if not step.get("columns"):
        return []
    rows = step.get("rows") or []
    lines = ["       " + " | ".join(step["columns"])]
    lines += ["       " + " | ".join(str(value) for value in row)
              for row in rows[:limit]]
    hidden = step["row_count"] - min(len(rows), limit)
    if hidden > 0:
        lines.append(f"       ... {hidden} more rows not shown")
    return lines


def result_to_dict(result):
    """An AgentResult as plain data, ready for json.dumps."""
    answer = result.answer.model_dump() if result.answer else None
    return {"answer": answer, "stopped_reason": result.stopped_reason,
            "turns": result.turns, "usage": result.usage,
            "error": result.error, "repairs": result.repairs,
            "blocked": result.blocked, "trace": result.trace}
