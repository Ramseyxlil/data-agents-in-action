"""Checks a query must pass before it runs.

sqlglot parses the model's SQL into a tree, so we can look at what the
query does instead of guessing from its first word. Every problem
comes back as a sentence written for the model: what is wrong and
what to send instead.

A check may only block a query when it is certain the query is wrong.
When it isn't sure, it lets the query through to EXPLAIN, which asks
the real database. A false block is worse than a missed one: the model
trusts our message, resends the same correct SQL, and burns its
repairs.
"""

import difflib

import sqlglot
from sandbox import run
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

# Statements that read. Anything else is refused before it runs.
READ_STATEMENTS = (exp.Select, exp.Union, exp.Intersect, exp.Except,
                   exp.Subquery)

# Nodes that change data, settings or the session. They are refused
# even when they hide inside a read, like a write in a CTE.
WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Create,
               exp.Drop, exp.Attach, exp.Detach, exp.Copy, exp.Pragma,
               exp.Set, exp.Install, exp.Use, exp.Command)

# Words that start a statement we never run. sqlglot can't parse some
# of them (EXPORT) and others only as a vague Command (LOAD, CALL).
BLOCKED_KEYWORDS = {
    "insert", "update", "delete", "create", "drop", "alter", "attach",
    "detach", "copy", "pragma", "set", "reset", "install", "load",
    "export", "import", "call", "use", "checkpoint", "vacuum",
}

# Every function that can reach a file, the network or the
# environment, in one place. Kora's answers are in its tables.
FILE_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "parquet_scan",
    "parquet_metadata", "parquet_schema", "read_json",
    "read_json_auto", "read_json_objects", "read_ndjson",
    "read_ndjson_auto", "read_text", "read_blob", "read_xlsx",
    "sniff_csv", "glob", "iceberg_scan", "delta_scan", "sqlite_scan",
    "postgres_scan", "mysql_scan", "getenv", "query", "query_table",
}


# Listing 4.5: checking a query before it runs
def check_query(sql, index):
    """Every problem with sql, as sentences. Empty means it may run."""
    keyword = first_word(sql)
    if keyword in BLOCKED_KEYWORDS:
        return [f"{keyword.upper()} is not allowed. This tool only "
                f"reads data: send one SELECT or WITH query."]
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s]
    except sqlglot.errors.ParseError as error:
        found = error.errors[0] if error.errors else {}
        return [f"The query does not parse: "
                f"{found.get('description', 'syntax error')} near "
                f"'{found.get('highlight', '')}'. Fix the syntax."]
    if len(statements) != 1:
        return [f"Send exactly one query. This text has "
                f"{len(statements)} statements."]
    tree = statements[0]
    problems = read_only_problems(tree)
    problems += file_problems(tree)
    if not problems:
        problems += name_problems(tree, index)
    return problems


def first_word(sql):
    """The statement's first keyword, lower case, skipping comments."""
    for line in sql.splitlines():
        text = line.split("--")[0].strip().lstrip("(")
        if text and not text.startswith("/*"):
            return text.split()[0].lower().rstrip(";")
    return ""


def read_only_problems(tree):
    """Problems if the query is anything but a read."""
    if not isinstance(tree, READ_STATEMENTS):
        kind = tree.key.upper()
        return [f"{kind} is not allowed. This tool only reads data: "
                f"send one SELECT or WITH query."]
    for node in tree.find_all(*WRITE_NODES):
        return [f"The query contains {node.key.upper()}, which is not "
                f"allowed. Send a query that only reads."]
    return []


def function_name(node):
    """A function's name as DuckDB spells it, lower case."""
    if isinstance(node, exp.Anonymous):
        return node.name.lower()
    return node.sql_name().lower()


# Listing 4.6: refusing files and the network
def file_problems(tree):
    """Problems if the query reads files, the network or settings."""
    problems = []
    for node in tree.find_all(exp.Func):
        name = function_name(node)
        if name in FILE_FUNCTIONS:
            problems.append(f"{name}() reads outside the database, "
                            f"which is not allowed. Query Kora's tables "
                            f"instead.")
    for table in tree.find_all(exp.Table):
        # FROM 'file.csv' reads a file with no function call at all.
        # sqlglot reads the quoted path as a table name, so look for
        # what a path has and a table name doesn't.
        if any(mark in table.name for mark in "./\\:"):
            problems.append(f"FROM '{table.name}' reads a file, "
                            f"which is not allowed. Query Kora's tables "
                            f"instead.")
    return problems


def name_problems(tree, index):
    """Unknown tables, and qualified columns their source lacks."""
    known = index["tables"]
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    problems = []
    for table in tree.find_all(exp.Table):
        name = table.name
        if not isinstance(table.this, exp.Identifier) or name in ctes:
            continue                      # a table function or a CTE
        if name not in known:
            problems.append(f"There is no table called {name}."
                            + suggest(name, known))
    if not problems:
        problems += column_problems(tree, index)
    return list(dict.fromkeys(problems))


def column_problems(tree, index):
    """Qualified columns that a source in their own scope lacks."""
    try:
        scopes = traverse_scope(tree)
    except SqlglotError:
        return []                         # can't tell, so EXPLAIN will
    problems = []
    for scope in scopes:
        for column in scope.columns:
            # An unqualified column, or an alias this scope can't see
            # (an outer query's, in a correlated subquery), is left
            # to EXPLAIN. The database's own error is never wrong.
            source = scope.sources.get(column.table)
            columns = source_columns(source, index)
            if columns is not None and column.name not in columns:
                problems.append(column_problem(
                    column.name, column.table, source, index))
    return problems


def source_columns(source, index):
    """The columns a source has, or None if we can't be certain."""
    if isinstance(source, exp.Table):
        if isinstance(source.this, exp.Identifier) and \
                source.name in index["tables"]:
            return list(index["tables"][source.name]["columns"])
        return None                       # a table function, like range()
    if isinstance(source, Scope):
        # A CTE or subquery has the columns its SELECT names. SELECT *
        # or an unnamed expression means we can't list them all.
        names = getattr(source.expression, "named_selects", [])
        if names and "*" not in names and "" not in names:
            return names
    return None


def column_problem(column, alias, source, index):
    """A sentence about a column a table, CTE or subquery lacks."""
    is_table = isinstance(source, exp.Table)
    what = f"Table {source.name}" if is_table else alias
    columns = source_columns(source, index)
    return (f"{what} has no column {column}."
            + suggest(column, columns)
            + f" Its columns are: {', '.join(columns)}.")


def suggest(name, choices):
    """' Did you mean: x?' for the closest names, or ''."""
    close = difflib.get_close_matches(name, list(choices), n=3,
                                      cutoff=0.6)
    return f" Did you mean: {', '.join(close)}?" if close else ""


def explain(sql, db_path):
    """Ask DuckDB to plan the query without running it.

    Returns None if it plans, or DuckDB's error. The planner catches
    what the parse can't, like an unqualified column that doesn't
    exist or a type that doesn't fit.
    """
    result = run("EXPLAIN " + sql, db_path, max_rows=1)
    return result["error"]
