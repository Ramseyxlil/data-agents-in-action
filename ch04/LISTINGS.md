# Chapter 4 listings

The 11 listings the chapter prints, in the order it teaches them:
schema linking, then checks before a query runs, then the sandbox,
then repair, then the failure-mode checks, and last the tool that
puts them together. Every listing is cut from [`ch04/end/`](end/), and a
`# Listing 4.N` comment marks where each one starts in the code. The
marker itself is not printed.

Line counts are the printed lines: the code plus the comments directly
above and inside it, which become #A annotations in the book. Every
line is 76 characters or fewer, and no listing is over 30 lines.

| Listing | What it shows | File | Function or name | Lines |
| --- | --- | --- | --- | --- |
| 4.1 | Scoring tables | [`schema_linking.py`](end/schema_linking.py) | `score_tables` | 18 |
| 4.2 | Picking tables | [`schema_linking.py`](end/schema_linking.py) | `link` | 16 |
| 4.3 | Checking a query first | [`checks.py`](end/checks.py) | `check_query` | 22 |
| 4.4 | Opening the sandbox | [`sandbox.py`](end/sandbox.py) | `open_sandbox` | 20 |
| 4.5 | Running in the sandbox | [`sandbox.py`](end/sandbox.py) | `run` | 26 |
| 4.6 | Choosing a repair hint | [`repair.py`](end/repair.py) | `hint_for` | 16 |
| 4.7 | Repair tries | [`agent.py`](end/agent.py) | `offer_repair` | 27 |
| 4.8 | Repeating joins | [`failure_modes.py`](end/failure_modes.py) | `inflating_joins` | 21 |
| 4.9 | A keyless join | [`failure_modes.py`](end/failure_modes.py) | `keyless_join_check` | 24 |
| 4.10 | Reconciling totals | [`failure_modes.py`](end/failure_modes.py) | `reconcile` | 20 |
| 4.11 | The guarded run_sql | [`tools.py`](end/tools.py) | `guarded_run_sql` | 22 |

What each listing shows, in more words:

- 4.1: scoring tables by the question's words.
- 4.2: picking tables, with a reason, and the tables that join them.
- 4.3: checking a query before it runs.
- 4.4: opening the sandbox, one comment per hole it closes.
- 4.5: running a query in the sandbox, never raising.
- 4.6: choosing a repair hint for an error.
- 4.7: repair tries, where only certain mistakes count.
- 4.8: finding joins that repeat rows, keys checked together.
- 4.9: a join with no key, only filters, so a total repeats a row.
- 4.10: reconciling with finance's closed totals.
- 4.11: the run_sql tool with every guard.

Not printed, but in the repo:

- `build_index` and `schema_text` in
  [`schema_linking.py`](end/schema_linking.py). The chapter shows their
  output: the schema index and the smaller schema the
  model sees, with real values.
- `short_values`, `table_terms`, `join_tables` and `shortest_path` in
  `schema_linking.py`, the helpers behind `build_index` and listings
  4.1 and 4.2.
- `file_problems` in [`checks.py`](end/checks.py). Its FILE_FUNCTIONS
  list is shown as a snippet.
- `read_only_problems`, `name_problems`, `column_problems`,
  `source_columns`, `column_problem`, `suggest` and `explain` in
  `checks.py`. The chapter quotes the READ_STATEMENTS and WRITE_NODES
  lists as snippets, and the rule at the top of the file: a check
  blocks only when it is certain.
- `execute` in [`sandbox.py`](end/sandbox.py), the same timer and
  fetch as before, on the sandbox connection.
- `empty_hint` in [`repair.py`](end/repair.py). The chapter shows its
  hint text as output.
- `column_hint`, `table_hint`, `type_hint`, `text_filters`,
  `filter_values` and `uses_a_try` in `repair.py`.
- `fanout_check`, `grain_check` and `left_join_filter_check` in
  [`failure_modes.py`](end/failure_modes.py). The chapter shows their
  warnings as output.
- `conjuncts`, `constant_filters`, `join_edges`, `repeats`,
  `summed_aliases`, `pins`, `left_join_pins`, `source_names`,
  `used_elsewhere`, `links`, `keyless_joins`, `aggregate_of`,
  `listed`, `single_number`, `asked_period` and `trusted_total` in
  `failure_modes.py`.
- `after_checks` in [`tools.py`](end/tools.py), which runs the five
  failure-mode checks on a clean result.
- `Guards` in [`agent.py`](end/agent.py), the switches for each guard,
  shown as a snippet.
- `start_session`, `use_run_sql`, `choose_hint` and the trace
  formatters in `agent.py`.
- [`ask.py`](end/ask.py), [`break_queries.py`](end/break_queries.py)
  and [`scorecard.py`](end/scorecard.py), the scripts the chapter
  runs.
