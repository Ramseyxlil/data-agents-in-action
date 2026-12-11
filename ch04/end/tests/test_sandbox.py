"""The sandbox: what still holds when a bad query gets through."""

from sandbox import open_sandbox, run


def test_result_shape_matches_run_sql(kora_db):
    result = run("SELECT COUNT(*) AS n FROM stores", kora_db)
    assert result == {"columns": ["n"], "rows": [[40]], "row_count": 1,
                      "truncated": False, "error": None}


def test_rows_are_capped_and_marked_truncated(kora_db):
    result = run("SELECT * FROM range(10)", kora_db, max_rows=3)
    assert result["row_count"] == 3
    assert result["truncated"] is True


def test_writes_are_refused(kora_db):
    result = run("DROP TABLE orders", kora_db)
    assert "read-only" in result["error"]


def test_files_are_refused(kora_db, tmp_path):
    path = tmp_path / "pretend.csv"
    path.write_text("a\n1\n", encoding="utf-8")
    for sql in (f"SELECT * FROM read_csv('{path.as_posix()}')",
                f"SELECT * FROM '{path.as_posix()}'"):
        assert "Permission Error" in run(sql, kora_db)["error"]


def test_settings_are_locked(kora_db):
    result = run("SET threads = 8", kora_db)
    assert "locked" in result["error"]
    con = open_sandbox(kora_db)
    try:
        threads = con.execute(
            "SELECT current_setting('threads')").fetchone()[0]
    finally:
        con.close()
    assert threads == 2


def test_slow_queries_are_interrupted(kora_db):
    sql = "SELECT COUNT(*) FROM order_lines a CROSS JOIN order_lines b"
    result = run(sql, kora_db, timeout_s=1)
    assert result["error"].startswith("Query stopped after 1 seconds")


def test_memory_hogs_are_stopped(kora_db):
    sql = ("SELECT list(a.order_line_id) FROM order_lines a "
           "CROSS JOIN range(100) r")
    result = run(sql, kora_db, memory_limit="64MB")
    assert "memory" in result["error"]


def test_never_raises(kora_db):
    assert run("this is not sql", kora_db)["error"]
    assert run("SELECT 1", "no/such/folder/kora.duckdb")["error"]
