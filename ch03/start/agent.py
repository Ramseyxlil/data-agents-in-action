"""The agent loop, written by hand.

Ask the model. If it asks for a tool, run the tool and send back the
result. Repeat until it calls final_answer or runs out of turns.

Chapter 3 change: the tools come from a connection (see
connections.py and mcp_tools.py), not from a fixed list. The loop
doesn't know or care whether a tool is local or served over MCP, or
whose data it reads.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import date

from answer import ANSWER_TOOL, Answer
from pydantic import ValidationError

try:
    # Kora's "today" lives in the repo's config. If the kora package
    # isn't on the path, fall back to the same date.
    from kora.config import AS_OF
except ImportError:
    AS_OF = date(2026, 8, 10)

# Still naive: the date and a note about each tool, nothing else. Any
# business meaning comes from the semantic model's own descriptions.
SYSTEM_PROMPT_TEMPLATE = """\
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

NUDGE = "Please call final_answer with your answer."

# How many result rows --trace prints. The trace itself keeps more
# (TRACE_ROWS in connections.py).
PRINT_ROWS = 10


@dataclass
class AgentResult:
    answer: Answer | None = None
    trace: list = field(default_factory=list)
    turns: int = 0
    stopped_reason: str = "error"
    usage: dict = field(default_factory=dict)
    error: str | None = None


def build_system_prompt(connection, as_of=None):
    """Fill the template with today's date and the tool notes."""
    today = as_of or AS_OF
    return SYSTEM_PROMPT_TEMPLATE.format(
        weekday=today.strftime("%A"), today=today.isoformat(),
        tool_notes="\n\n".join(connection.prompt_notes()))


def run_agent(question, model, connection, max_turns=6, as_of=None):
    """Answer one question: ask the model, run its tools, repeat."""
    system = build_system_prompt(connection, as_of)
    tools = connection.tools() + [ANSWER_TOOL]
    messages = [{"role": "user", "content": question}]
    result = AgentResult()
    nudged = False

    for turn in range(1, max_turns + 1):
        result.turns = turn
        reply = call_model(model, system, messages, tools, result)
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

        for call in reply.tool_calls:
            answer, output = handle_tool_call(call, connection,
                                              result)
            if answer is not None:
                result.answer = answer
                result.stopped_reason = "answered"
                return result
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": output})

    result.stopped_reason = "max_turns"
    return result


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


def handle_tool_call(call, connection, result):
    """Run one tool call. Returns (answer, None) or (None, output)."""
    names = [tool["name"] for tool in connection.tools()]
    if call.name in names:
        output = connection.run(call.name, call.arguments, result.trace)
        return None, json.dumps(output)
    if call.name == "final_answer":
        try:
            return Answer.model_validate(call.arguments), None
        except ValidationError as error:
            # Send the problem back so the model can fix its answer.
            result.trace.append({"step": "answer_rejected",
                                 "error": str(error)})
            return None, f"final_answer was not valid: {error}"
    result.trace.append({"step": "unknown_tool", "tool": call.name})
    return None, f"There is no tool called {call.name}."


def format_trace(trace):
    """Turn a trace into readable lines for the terminal."""
    lines = []
    for step in trace:
        kind = step["step"]
        if kind == "model":
            asked = ", ".join(step["tools"]) or "no tool"
            lines.append(f"[model {step['seconds']}s] asks for {asked}")
            if step["text"]:
                lines.append(f"    says: {step['text'].strip()}")
        elif kind == "query":
            lines += format_query(step)
        elif kind == "result":
            if step["error"]:
                lines.append(f"  -> error: {step['error']}")
            else:
                cut = " (truncated)" if step["truncated"] else ""
                lines.append(f"  -> {step['row_count']} rows{cut} "
                             f"in {step['seconds']}s")
                lines += format_rows(step)
        else:
            detail = step.get("error") or step.get("tool") or ""
            lines.append(f"[{kind}] {detail}".rstrip())
    return "\n".join(lines)


def format_query(step):
    """A query step as lines: the tool, who it ran as, the SQL."""
    lines = [f"  {step['tool']} as {step['ran_as']}:"]
    if step["tool"] != "run_sql":
        lines.append(f"      request: {json.dumps(step['arguments'])}")
    sql = step["sql"] or "(no SQL was run)"
    lines += [f"      {line}" for line in sql.splitlines()]
    if step["params"]:
        lines.append(f"      params: {step['params']}")
    return lines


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
            "error": result.error, "trace": result.trace}
