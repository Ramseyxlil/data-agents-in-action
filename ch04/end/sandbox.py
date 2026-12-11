"""A locked-down DuckDB connection for running the model's SQL.

The checks look at a query before it runs. The sandbox is what still
holds if a bad query gets past them: it limits what any query can
reach, how much memory it can use and how long it can take.
"""

import threading
from decimal import Decimal

import duckdb

MEMORY_LIMIT = "256MB"
THREADS = 2


def to_json(value):
    """Turn one database value into something json.dumps accepts."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    # Money comes back as an exact Decimal. A float is plenty for an
    # answer, and JSON has no decimal type.
    if isinstance(value, Decimal):
        return float(value)
    # Dates and anything unusual become text, like 2026-08-10.
    return str(value)


def empty_result(error=None):
    """The run_sql result shape, with nothing in it yet."""
    return {"columns": [], "rows": [], "row_count": 0,
            "truncated": False, "error": error}


# Listing 4.7: opening the sandbox
def open_sandbox(db_path, memory_limit=MEMORY_LIMIT):
    """A read-only connection that can't reach files or change itself."""
    # DuckDB refuses every write on this connection, whatever the SQL.
    con = duckdb.connect(str(db_path), read_only=True)
    # No files and no network: read_csv, FROM 'x.csv', COPY and ATTACH
    # all fail.
    con.execute("SET enable_external_access = false")
    # No extension can be installed or loaded behind our back.
    con.execute("SET autoinstall_known_extensions = false")
    con.execute("SET autoload_known_extensions = false")
    # A query that needs more memory than this fails, instead of
    # slowing the whole laptop down.
    con.execute(f"SET memory_limit = '{memory_limit}'")
    # And it can't get round the limit by spilling to disk.
    con.execute("SET max_temp_directory_size = '0KiB'")
    # A runaway query can't take every core.
    con.execute(f"SET threads = {THREADS}")
    # Last, so no query can undo any of the settings above.
    con.execute("SET lock_configuration = true")
    return con


def execute(sql, db_path, limit, timeout_s, memory_limit):
    """Run sql in the sandbox and fetch up to limit rows."""
    con = open_sandbox(db_path, memory_limit)
    # DuckDB has no per-query timeout, so a timer interrupts it.
    timer = threading.Timer(timeout_s, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(sql)
        columns = [column[0] for column in cursor.description]
        return columns, cursor.fetchmany(limit)
    finally:
        timer.cancel()
        con.close()


# Listing 4.8: running a query in the sandbox
def run(sql, db_path, max_rows=200, timeout_s=10,
        memory_limit=MEMORY_LIMIT):
    """Run one query in the sandbox. Never raises."""
    result = empty_result()
    try:
        # One extra row tells us the answer was cut off.
        columns, rows = execute(sql, db_path, max_rows + 1, timeout_s,
                                memory_limit)
    except duckdb.InterruptException:
        result["error"] = (f"Query stopped after {timeout_s} seconds. "
                           f"Filter or aggregate earlier.")
        return result
    except duckdb.OutOfMemoryException:
        result["error"] = (f"Query needed more than {memory_limit} of "
                           f"memory and was stopped. Check your joins.")
        return result
    except Exception as error:
        # Anything else, from a bad name to a refused file read, goes
        # back to the model as text.
        result["error"] = str(error)
        return result
    result["columns"] = columns
    result["rows"] = [[to_json(v) for v in row] for row in rows[:max_rows]]
    result["row_count"] = len(result["rows"])
    result["truncated"] = len(rows) > max_rows
    return result
