"""Hints that help the model fix a failed or empty query.

A raw DuckDB error says what went wrong. A hint adds what the model
needs to fix it: the names that do exist, a column's real type, or
the values a text column really holds. The model still writes the new
query. We only give it better material.
"""

import difflib
import re

import sqlglot
from sqlglot import exp

# How many times the agent may retry after a failed query before it
# stops. Each try costs a model call. Only certain mistakes count: a
# database error, a blocked query, or a filter value that doesn't
# exist. An empty result that may be right costs nothing, and
# max_turns still bounds the loop.
MAX_REPAIRS = 2

# Sent instead of a hint when the model resends SQL that just failed.
# Showing the same hint again would only invite the same query.
SAME_QUERY = ("This is the same query as before. Change it, or "
              "explain why it's right.")

MISSING_COLUMN = [
    re.compile(r'column named "(\w+)"'),
    re.compile(r'column "(\w+)" not found'),
    re.compile(r"has no column (\w+)"),
]
MISSING_TABLE = [
    re.compile(r"Table with name (\w+) does not exist"),
    re.compile(r"no table called (\w+)"),
]
TYPE_ERROR = re.compile(
    r"argument types|Conversion Error|Cannot compare|Cannot mix|"
    r"could not convert|Type mismatch", re.IGNORECASE)


# Listing 4.9: choosing a repair hint
def hint_for(error, sql, index):
    """A hint for a failed query, or an empty one if error is None."""
    tables = query_tables(sql, index)
    if error is None:
        return empty_hint(sql, tables, index)
    for pattern in MISSING_COLUMN:
        found = pattern.search(error)
        if found:
            return column_hint(found.group(1), tables, index)
    for pattern in MISSING_TABLE:
        found = pattern.search(error)
        if found:
            return table_hint(found.group(1), index)
    if TYPE_ERROR.search(error):
        return type_hint(sql, tables, index)
    return None


def query_tables(sql, index):
    """Alias -> real table for every known table the query names."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError:
        return {}
    return {table.alias_or_name: table.name
            for table in tree.find_all(exp.Table)
            if table.name in index["tables"]}


def closest(name, choices):
    """Up to three names that look like name."""
    return difflib.get_close_matches(name, list(choices), n=3,
                                     cutoff=0.5)


def column_hint(column, tables, index):
    """The closest real columns in the tables the query uses."""
    lines = []
    for table in dict.fromkeys(tables.values()):
        columns = index["tables"][table]["columns"]
        near = closest(column, columns)
        if near:
            lines.append(f"{table} has {', '.join(near)}")
    if not lines:
        return f"No table in the query has a column like {column}."
    return (f"There is no column {column}. Closest real columns: "
            + "; ".join(lines) + ".")


def table_hint(table, index):
    """The closest real table names."""
    near = closest(table, index["tables"])
    if not near:
        return f"There is no table {table}."
    return (f"There is no table {table}. Closest real tables: "
            f"{', '.join(near)}.")


def type_hint(sql, tables, index):
    """The real type of every column the query uses."""
    used = used_columns(sql)
    lines = []
    for table in dict.fromkeys(tables.values()):
        for column, data_type in index["tables"][table]["columns"].items():
            if column in used:
                lines.append(f"{table}.{column} is {data_type}")
    if not lines:
        return None
    return "Check the types. " + "; ".join(lines) + "."


def used_columns(sql):
    """The names of every column the query mentions."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError:
        return set()
    return {column.name for column in tree.find_all(exp.Column)}


def text_filters(sql):
    """(table alias, column, value) for each col = 'text' or IN filter."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError:
        return []
    found = []
    for node in tree.find_all(exp.EQ, exp.In):
        column = node.find(exp.Column)
        for value in node.find_all(exp.Literal):
            if column is not None and value.is_string:
                found.append((column.table, column.name, value.name))
    return found


def filter_values(sql, tables, index):
    """(bad, good): text filters whose value is or isn't real."""
    bad, good = [], []
    for alias, column, value in text_filters(sql):
        names = [tables[alias]] if alias in tables else tables.values()
        for table in dict.fromkeys(names):
            values = index["tables"][table]["values"].get(column)
            if values is None:
                continue
            if value in values:
                good.append(f"{table}.{column} = '{value}'")
                continue
            shown = ", ".join(f"'{v}'" for v in values)
            bad.append(f"{table}.{column} holds only {shown} "
                       f"(you used '{value}')")
    return list(dict.fromkeys(bad)), list(dict.fromkeys(good))


def uses_a_try(error, sql, index):
    """True if this failed or empty result should cost a repair try."""
    if error is not None:
        return True
    # An empty result with only real values may be the right answer,
    # like no orders yet this week. Only a value that doesn't exist
    # is certainly a mistake.
    bad, _ = filter_values(sql, query_tables(sql, index), index)
    return bool(bad)


# Listing 4.10: a hint for a query that found nothing
def empty_hint(sql, tables, index):
    """Real values for bad text filters, or a nudge if all are real."""
    bad, good = filter_values(sql, tables, index)
    # No rows can be the right answer, so the hint never says it's
    # wrong. It shows what the columns really hold, or, when every
    # value is real, points at what else could empty the result.
    start = "The query found nothing. That may be correct. "
    if bad:
        return start + "If you expected rows: " + "; ".join(bad) + "."
    if good:
        return (start + "Its filters use real values ("
                + ", ".join(good) + "), so if you expected rows, "
                "check the joins and the date range.")
    return None
