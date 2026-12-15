# Chapter 4: Make the agent's SQL safe and correct

The naive agent sent whatever SQL the model wrote straight to the
database. This chapter puts guards around every query:

- Schema linking ([`schema_linking.py`](end/schema_linking.py)) shows
  the model only the tables a question needs, with the real values of
  short text columns like `region` and `status`, and says why it
  picked each table.
- Checks ([`checks.py`](end/checks.py)) parse the SQL with sqlglot
  before it runs. One statement, reads only, no files or network, and
  only tables and columns that exist. DuckDB's EXPLAIN then catches
  what the parse can't. A check blocks only when it is certain.
  Anything it can't be sure of goes on to EXPLAIN.
- The sandbox ([`sandbox.py`](end/sandbox.py)) runs the query on a
  read-only connection with no file or network access, a memory
  limit, two threads and a timeout, and locks those settings so the
  query can't undo them.
- Repair ([`repair.py`](end/repair.py)) adds a hint when a query
  fails or finds nothing: the closest real names, a column's real
  type, or the values a text column really holds. Only certain
  mistakes cost one of the agent's two tries: an error, a blocked
  query, or a filter value that doesn't exist. An empty result that
  may be right gets a hint for free. Resending a query that just
  failed is called out.
- Failure-mode checks ([`failure_modes.py`](end/failure_modes.py))
  look at queries that ran cleanly: a join that repeats rows, a
  filter in a LEFT JOIN's ON clause that filters nothing, a table
  joined with no key so its rows are summed once per row before it, a
  table too coarse for the question, and a revenue number that
  disagrees with finance's closed totals.

The run_sql tool in [`tools.py`](end/tools.py) sends each query
through whichever guards are on. With every guard off, the agent
behaves exactly as the naive one did, so you can compare the two.

Some wrong answers get past every guard. A query on the wrong table,
or one that filters on the wrong kind of year, runs cleanly and
returns a number. Only `reconcile` can catch that, and only for a
region and period finance has already closed.
[`break_queries.py`](end/break_queries.py) shows both cases.

The agent runs as one service account that can read every table.
There is no sign-in, token or MCP server in this chapter. Everything
runs on your laptop. No cloud account is needed.

## Before you start

From the repo root, with your virtual environment active:

```bash
pip install -r requirements-dev.txt
python scripts/setup_kora.py
```

This chapter adds `sqlglot` to the requirements. Your `.env` needs
your model provider settings, as before.

## See what each guard stops, without a model

```bash
python ch04/end/break_queries.py
```

No key needed. It sends hand-written queries through the old run_sql
tool, the checks, the sandbox on its own, and the failure-mode
checks:

- Dangerous: a DROP, a second statement, reading a file on your
  laptop, a cross join that never ends, and a query that eats memory.
- Broken: a misspelled column, a missing table, and a filter value in
  the wrong case.
- Clean but wrong: the wrong table, a join that repeats rows, the
  wrong grain, and a calendar year instead of a fiscal one, each with
  its right answer from the truth SQL. Some are queries the model
  really wrote in a scorecard run: a fan-out, a filter in a LEFT
  JOIN's ON clause, a join with no key, and two maximums taken from
  different rows.
- Right: correct queries that look risky, which no guard should
  flag, like an alias reused inside a CTE.

It ends with the wrong numbers nothing caught and the right answers
flagged anyway. The results are saved
in `ch04/end/results/`, which git ignores.

## Ask a question

```bash
python ch04/end/ask.py --trace "What was North's revenue last quarter?"
python ch04/end/ask.py --guards off --trace \
    "What was North's revenue last quarter?"
python ch04/end/ask.py --no-repair --trace \
    "How many orders were cancelled in calendar year 2025?"
```

- `--guards on` (the default) turns every guard on. `--guards off` is
  the naive agent.
- `--no-linking`, `--no-checks`, `--no-repair` and
  `--no-failure-checks` turn one guard off at a time.
- `--tools sql` (the default) offers raw SQL only. `--tools semantic`
  offers the semantic model only, and `--tools both` offers both.
- `--trace` prints every step: the tables linking picked and why,
  blocked queries, repair hints and failure-mode warnings.
- `--json`, `--provider` and `--max-turns` work as before.

## The scorecard

```bash
python ch04/end/scorecard.py --runs 3
python ch04/end/scorecard.py --rescore ch04/end/results/<file>.json
```

It asks all 12 questions `--runs` times with guards off, then with
guards on, using raw SQL. The table shows passes side by side, by
question and by level. It also measures the guards on the guarded
runs: repair tries, hints, blocked queries, false blocks (blocks
DuckDB's EXPLAIN would have passed), warnings, and wrong answers
whose text holds a right value. `--guards off|on|both`, `--level`
and `--tools` narrow it down. Every run is saved with a `meta` block
saying what produced it: the model, the library versions, the guard
settings and the git commit. `--rescore` judges a saved file again
without calling a model, and works out false blocks from the saved
SQL.

## Tests

```bash
pytest ch04/end/tests
pytest -m live ch04/end/tests/test_live.py
```

The first runs without a key or a network, using a fake model. The
second asks a real model one question with guards on and costs a
little.

## start/ and end/

[`end/`](end/) is the finished code. [`start/`](start/) is the same
code with the functions you write in the chapter replaced by TODOs.
Don't edit `start/` by hand. It is built from `end/` and
[`start_stubs.toml`](start_stubs.toml):

```bash
python scripts/make_start.py ch04
```

The listings the chapter prints are in [`LISTINGS.md`](LISTINGS.md).
