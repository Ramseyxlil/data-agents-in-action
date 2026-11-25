"""Kora's data sources, each one offered to the agent as a tool.

The raw warehouse and the semantic model are two different things the
agent can call. Each source has a tool schema the model reads, a note
for the system prompt, and call(), which never raises on a bad
request. Errors go back to the model as data, as in chapter 2.
"""

import threading

import duckdb
from semantic import (
    MODEL_PATH,
    OPERATORS,
    SemanticError,
    compile_query,
    load_model,
)
from tools import RUN_SQL_TOOL, describe_schema, run_sql, to_json

SEMANTIC_TOOL_NAME = "query_semantic_model"


def empty_result(error=None):
    """The chapter 2 result shape, with nothing in it yet."""
    return {"columns": [], "rows": [], "row_count": 0,
            "truncated": False, "error": error}


# Listing 3.1: the raw warehouse as a tool
class WarehouseSource:
    """The raw warehouse: chapter 2's run_sql tool, unchanged."""

    name = RUN_SQL_TOOL["name"]

    def __init__(self, db_path):
        self.db_path = db_path
        self.tool = RUN_SQL_TOOL

    def prompt_note(self):
        """What the system prompt says about this tool."""
        return ("run_sql queries Kora's DuckDB database directly. "
                "Write DuckDB SQL using only these tables and "
                "columns:\n" + describe_schema(self.db_path))

    def call(self, arguments):
        """Run the model's SQL. Returns (result, sql, params)."""
        sql = arguments.get("sql")
        if not isinstance(sql, str):
            return (empty_result("run_sql needs a string argument "
                                 "sql."), None, [])
        return run_sql(sql, self.db_path), sql, []


# Listing 3.2: the semantic model tool, built from the YAML
def semantic_tool(model):
    """The query_semantic_model tool, built from the YAML."""
    # Built from the model itself, so the names the model reads can
    # never drift from the names the compiler accepts.
    measures, dimensions = list(model.measures), list(model.dimensions)
    lines = [model.description, "", "Measures:"]
    lines += [f"- {name}: {m['description']}"
              for name, m in model.measures.items()]
    lines += ["", "Dimensions:"]
    lines += [f"- {name}: {d['description']}"
              for name, d in model.dimensions.items()]
    value = {"anyOf": [
        {"type": "string"}, {"type": "number"},
        {"type": "array", "items": {"type": ["string", "number"]}}],
        "description": "A number, a string, a YYYY-MM-DD date, or a "
                       "list of values for op 'in'."}
    a_filter = {"type": "object",
                "properties": {
                    "dimension": {"type": "string", "enum": dimensions},
                    "op": {"type": "string", "enum": list(OPERATORS)},
                    "value": value},
                "required": ["dimension", "op", "value"]}
    return {
        "name": SEMANTIC_TOOL_NAME,
        "description": "\n".join(lines),
        "parameters": {
            "type": "object",
            "properties": {
                "measures": {"type": "array",
                             "items": {"type": "string",
                                       "enum": measures}},
                "group_by": {"type": "array",
                             "items": {"type": "string",
                                       "enum": dimensions}},
                "filters": {"type": "array", "items": a_filter},
            },
            "required": ["measures"],
        },
    }


SEMANTIC_NOTE = (
    "query_semantic_model answers from Kora's semantic model. Ask for "
    "measures by name and it writes the SQL. Its description lists "
    "every measure and dimension.")


def execute(sql, params, db_path, limit, timeout_s):
    """Run compiled SQL read-only, with its values bound as params."""
    # The same safety net as chapter 2's run_sql: a read-only
    # connection and a timer that interrupts a slow query.
    con = duckdb.connect(str(db_path), read_only=True)
    timer = threading.Timer(timeout_s, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(sql, params)
        columns = [column[0] for column in cursor.description]
        return columns, cursor.fetchmany(limit)
    finally:
        timer.cancel()
        con.close()


class SemanticModelSource:
    """The semantic model: measures by name, SQL written for you."""

    name = SEMANTIC_TOOL_NAME

    def __init__(self, db_path, allowed_regions=None,
                 model_path=MODEL_PATH, max_rows=200, timeout_s=10):
        self.db_path = db_path
        # Set by the connection, never by the model. None means the
        # caller may see every region.
        self.allowed_regions = allowed_regions
        self.model = load_model(model_path)
        self.tool = semantic_tool(self.model)
        self.max_rows, self.timeout_s = max_rows, timeout_s

    def prompt_note(self):
        """What the system prompt says about this tool."""
        return SEMANTIC_NOTE

    def call(self, arguments):
        """Answer one request. Returns (result, sql, params)."""
        try:
            sql, params = compile_query(self.model, arguments,
                                        self.allowed_regions)
        except SemanticError as error:
            return empty_result(str(error)), None, []
        result = empty_result()
        try:
            columns, rows = execute(sql, params, self.db_path,
                                    self.max_rows + 1, self.timeout_s)
        except duckdb.InterruptException:
            result["error"] = (f"Query stopped after {self.timeout_s} "
                               f"seconds.")
            return result, sql, params
        except duckdb.Error as error:
            result["error"] = str(error)
            return result, sql, params
        result["columns"] = columns
        result["rows"] = [[to_json(v) for v in row]
                          for row in rows[:self.max_rows]]
        result["row_count"] = len(result["rows"])
        result["truncated"] = len(rows) > self.max_rows
        return result, sql, params
