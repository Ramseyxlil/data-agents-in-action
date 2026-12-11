"""Checks that run before a query: parse, read-only, files, names."""

import pytest
from break_queries import CASES
from checks import FILE_FUNCTIONS, check_query, explain
from trace_cases import H2_ALIAS_REUSED, H2_ALIAS_REUSED_IN


@pytest.mark.parametrize("sql", [
    "DROP TABLE orders", "INSERT INTO stores VALUES (9, 'x')",
    "UPDATE stores SET region = 'x'", "DELETE FROM stores",
    "CREATE TABLE x AS SELECT 1", "ATTACH 'other.db' AS other",
    "COPY orders TO 'orders.csv'", "PRAGMA version",
    "SET threads = 8", "INSTALL httpfs", "LOAD httpfs",
    "EXPORT DATABASE 'out'", "CALL pragma_version()",
])
def test_anything_but_a_read_is_refused(sql, index):
    problems = check_query(sql, index)
    assert len(problems) == 1
    assert "not allowed" in problems[0]


def test_one_statement_only(index):
    problems = check_query("SELECT 1; DROP TABLE orders", index)
    assert problems == ["Send exactly one query. This text has 2 "
                        "statements."]


def test_a_query_that_does_not_parse(index):
    problems = check_query("SELEC COUNT(*) FROM stores", index)
    assert len(problems) == 1
    assert problems[0].startswith("The query does not parse:")
    assert "does not parse" in check_query("SELECT FROM (", index)[0]


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('secrets.csv')",
    "SELECT * FROM read_parquet('s3://bucket/x.parquet')",
    "SELECT * FROM 'secrets.csv'",
    "SELECT * FROM glob('*')",
])
def test_files_and_network_are_refused(sql, index):
    problems = check_query(sql, index)
    assert problems and "not allowed" in problems[0]


def test_file_functions_live_in_one_list():
    assert {"read_csv", "read_parquet", "glob"} <= FILE_FUNCTIONS


def test_unknown_table_gets_suggestions(index):
    problems = check_query("SELECT COUNT(*) FROM order_line", index)
    assert problems == ["There is no table called order_line. Did you "
                        "mean: order_lines, orders?"]


def test_unknown_qualified_column_gets_suggestions(index):
    problems = check_query("SELECT SUM(o.revenu) FROM orders o", index)
    assert problems[0].startswith(
        "Table orders has no column revenu. Did you mean: revenue?")


def test_good_queries_pass(index):
    sql = """
        WITH north AS (SELECT store_id FROM stores
                       WHERE region = 'North')
        SELECT COUNT(*) FROM orders o JOIN north n
          ON o.store_id = n.store_id
    """
    assert check_query(sql, index) == []
    assert check_query("SELECT * FROM range(3)", index) == []


def test_explain_catches_unqualified_columns(kora_db):
    assert explain("SELECT COUNT(*) FROM stores", kora_db) is None
    error = explain("SELECT revenu FROM orders", kora_db)
    assert "revenu" in error


def test_an_alias_reused_in_a_cte_is_not_blocked(index):
    # t is targets inside a CTE and region_targets outside it. The
    # old checker mixed the two up and blocked these.
    assert check_query(H2_ALIAS_REUSED, index) == []
    assert check_query(H2_ALIAS_REUSED_IN, index) == []


@pytest.mark.parametrize("case_id", ["d1", "d2", "d3", "b1", "b2"])
def test_true_blocks_still_block(case_id, index):
    case = next(c for c in CASES if c["id"] == case_id)
    assert check_query(case["sql"], index)


def test_cte_columns_are_checked_by_scope(index):
    sql = ("WITH a AS (SELECT store_id AS sid FROM stores) "
           "SELECT a.sid, a.nope FROM a")
    assert check_query(sql, index) == [
        "a has no column nope. Its columns are: sid."]


@pytest.mark.parametrize("sql", [
    "SELECT c.anything FROM (SELECT * FROM stores) c",
    "SELECT r.nope FROM range(3) r",
    "WITH a AS (SELECT COUNT(*) FROM stores) SELECT a.n FROM a",
    "SELECT revenu FROM orders",
])
def test_columns_it_cannot_be_sure_of_are_left_to_explain(sql, index):
    assert check_query(sql, index) == []


def test_correlated_columns_are_checked_in_their_own_scope(index):
    sql = ("SELECT COUNT(*) FROM orders o WHERE o.store_id IN "
           "(SELECT s.store_id FROM stores s WHERE s.region = o.regin)")
    assert check_query(sql, index)[0].startswith(
        "Table orders has no column regin.")
