"""Schema linking: show the model only the tables a question needs.

The naive agent gets every table in the prompt and has to guess which
ones matter. Here we build an index of the database once, match the
question's words against table names, column names and the values of
short text columns, and hand the model a smaller schema with the real
values it can filter on.

This is plain word matching, not meaning. It can't know that
"revenue" in a finance question means invoices and not orders. It
only narrows the field and says why it picked each table.
"""

import re
from collections import deque

import duckdb

# A text column with at most this many distinct values is a list of
# codes, like a status or a region. Its values go in the index, so a
# question that says "North" finds the columns that hold 'North'.
MAX_VALUES = 30

# How much a match counts, by where the word was found.
TABLE_WEIGHT, COLUMN_WEIGHT, VALUE_WEIGHT = 3, 2, 2

STOPWORDS = {
    "a", "about", "all", "an", "and", "are", "at", "by", "did", "do",
    "does", "for", "from", "get", "had", "has", "have", "how", "in",
    "is", "it", "kora", "many", "much", "of", "on", "or", "s", "show",
    "the", "their", "there", "to", "total", "was", "we", "were",
    "what", "when", "which", "who", "with",
}

# Date columns that join to fiscal_calendar.calendar_date. There is no
# foreign key for these in the database, so they are listed by hand.
DATE_JOINS = [
    ("invoices", "invoice_date"), ("orders", "order_date"),
    ("returns", "return_date"), ("commission_paid", "paid_date"),
]

COLUMNS_SQL = """
    SELECT table_name, column_name, data_type
    FROM information_schema.columns
    WHERE table_schema = 'main'
    ORDER BY table_name, ordinal_position
"""

FOREIGN_KEYS_SQL = """
    SELECT table_name, constraint_column_names[1],
           referenced_table, referenced_column_names[1]
    FROM duckdb_constraints()
    WHERE constraint_type = 'FOREIGN KEY'
    ORDER BY ALL
"""


# Listing 4.1: building the schema index
def build_index(db_path):
    """Read tables, columns, short value lists and join paths once."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = {}
        for table, column, data_type in con.execute(
                COLUMNS_SQL).fetchall():
            info = tables.setdefault(table, {"columns": {}, "values": {}})
            info["columns"][column] = data_type
        for table, info in tables.items():
            info["values"] = short_values(con, table, info["columns"])
        joins = [tuple(row) for row in
                 con.execute(FOREIGN_KEYS_SQL).fetchall()]
    finally:
        con.close()
    joins += [(table, column, "fiscal_calendar", "calendar_date")
              for table, column in DATE_JOINS]
    return {"tables": tables, "joins": joins}


def short_values(con, table, columns):
    """The distinct values of each short text column in one table."""
    values = {}
    for column, data_type in columns.items():
        if data_type != "VARCHAR":
            continue
        found = con.execute(
            f'SELECT DISTINCT "{column}" FROM "{table}" '
            f'WHERE "{column}" IS NOT NULL ORDER BY 1 '
            f"LIMIT {MAX_VALUES + 1}").fetchall()
        if len(found) <= MAX_VALUES:
            values[column] = [row[0] for row in found]
    return values


def stem(word):
    """A crude singular: stores -> store, categories -> category."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text):
    """The question's words, lower case, stemmed, stopwords dropped."""
    found = re.findall(r"[a-z0-9]+", text.lower())
    return [stem(word) for word in found if word not in STOPWORDS]


def table_terms(table, info, table_names=()):
    """Every word that points at this table: (word, weight, why)."""
    terms = [(word, TABLE_WEIGHT, "table name")
             for word in words(table.replace("_", " "))]
    for column in info["columns"]:
        # Key columns like store_id are in many tables. They say how
        # tables join, not what a question is about.
        if column.endswith("_id"):
            continue
        terms += [(word, COLUMN_WEIGHT, f"column {column}")
                  for word in words(column.replace("_", " "))]
    for column, values in info["values"].items():
        # A value that is itself a table name (data_loads lists them)
        # would make that table match every question about anything.
        for value in values:
            if value in table_names:
                continue
            terms += [(word, VALUE_WEIGHT, f"{column} = '{value}'")
                      for word in words(str(value))]
    return terms


# Listing 4.2: scoring tables by the question's words
def score_tables(question, index):
    """Score each table by the question words it matches."""
    matches = {}                       # word -> {table: (weight, why)}
    names = set(index["tables"])
    for table, info in index["tables"].items():
        for word, weight, why in table_terms(table, info, names):
            best = matches.setdefault(word, {}).get(table)
            if best is None or weight > best[0]:
                matches[word][table] = (weight, why)
    scores, reasons = {}, {}
    for word in dict.fromkeys(words(question)):
        hits = matches.get(word, {})
        for table, (weight, why) in hits.items():
            # A word found in many tables tells us little, so its
            # weight is shared between them.
            scores[table] = scores.get(table, 0) + weight / len(hits)
            reasons.setdefault(table, []).append(f"'{word}' ({why})")
    return scores, reasons


# Listing 4.3: picking tables and the tables that join them
def link(question, index, max_tables=5):
    """Pick the tables for a question, with a reason for each."""
    scores, reasons = score_tables(question, index)
    ranked = sorted(scores, key=lambda t: (-scores[t], t))
    picked = {table: "matches " + ", ".join(reasons[table])
              for table in ranked[:max_tables]}
    for table, why in join_tables(list(picked), index["joins"]).items():
        picked.setdefault(table, why)
    tables = index["tables"]
    return {
        "tables": picked,
        "columns": {t: tables[t]["columns"] for t in picked},
        "values": {t: tables[t]["values"] for t in picked},
        "joins": [j for j in index["joins"]
                  if j[0] in picked and j[2] in picked],
    }


def join_tables(picked, joins):
    """Tables needed to join the picked ones together, with reasons."""
    graph = {}
    for left, _, right, _ in joins:
        graph.setdefault(left, set()).add(right)
        graph.setdefault(right, set()).add(left)
    # Grow one joined group from the best table that joins anything,
    # adding each other picked table by its shortest path to the group.
    joinable = [table for table in picked if table in graph]
    group, added = set(joinable[:1]), {}
    for table in joinable[1:]:
        paths = [shortest_path(table, member, graph) for member in group]
        path = min((p for p in paths if p), key=len, default=[])
        for step in path[1:-1]:
            if step not in picked and step not in added:
                added[step] = f"joins {table} to {path[-1]}"
        group.update(path or [table])
    return added


def shortest_path(start, goal, graph):
    """The fewest-hops path between two tables, or [] if none."""
    previous = {start: None}
    queue = deque([start])
    while queue:
        table = queue.popleft()
        if table == goal:
            path = []
            while table is not None:
                path.append(table)
                table = previous[table]
            return path[::-1]
        for neighbour in sorted(graph.get(table, ())):
            if neighbour not in previous:
                previous[neighbour] = table
                queue.append(neighbour)
    return []


# Listing 4.4: the smaller schema the model sees
def schema_text(linked):
    """The picked tables as schema lines, with their real values."""
    lines = []
    for table, columns in linked["columns"].items():
        cols = ", ".join(f"{c} {t}" for c, t in columns.items())
        lines.append(f"{table}({cols})")
        for column, values in linked["values"][table].items():
            shown = ", ".join(f"'{v}'" for v in values)
            lines.append(f"  {column} values: {shown}")
    if linked["joins"]:
        lines.append("Joins:")
        lines += [f"  {a}.{b} = {c}.{d}" for a, b, c, d in linked["joins"]]
    return "\n".join(lines)
