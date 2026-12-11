# Chapter 4 listings

The planned listings in the order the chapter teaches them: schema
linking, then checks before a query runs, then the sandbox, then
repair, then the failure-mode checks, and last the tool and the
switches that put them together. Every listing is cut from
`ch04/end/`, and a `# Listing 4.N` comment marks where each one
starts in the code. The marker itself is not printed.

Line counts are the printed lines: the code plus the comments directly
above and inside it, which become #A annotations in the book. Every
line is 76 characters or fewer, and no listing is over 30 lines.

| Listing | What it shows | File | Function or name | Lines |
| --- | --- | --- | --- | --- |
| 4.1 | Building the schema index: columns, short value lists, joins | `schema_linking.py` | `build_index` | 18 |
| 4.2 | Scoring tables by the question's words | `schema_linking.py` | `score_tables` | 18 |
| 4.3 | Picking tables, with a reason, and the tables that join them | `schema_linking.py` | `link` | 16 |
| 4.4 | The smaller schema the model sees, with real values | `schema_linking.py` | `schema_text` | 13 |
| 4.5 | Checking a query before it runs | `checks.py` | `check_query` | 22 |
| 4.6 | Refusing files and the network | `checks.py` | `file_problems` | 18 |
| 4.7 | Opening the sandbox, one comment per hole it closes | `sandbox.py` | `open_sandbox` | 20 |
| 4.8 | Running a query in the sandbox, never raising | `sandbox.py` | `run` | 26 |
| 4.9 | Choosing a repair hint for an error | `repair.py` | `hint_for` | 16 |
| 4.10 | A hint for a query that found nothing: bad values, or the joins | `repair.py` | `empty_hint` | 14 |
| 4.11 | Repair tries: only certain mistakes count | `agent.py` | `offer_repair` | 27 |
| 4.12 | Finding joins that repeat rows, keys checked together | `failure_modes.py` | `inflating_joins` | 21 |
| 4.13 | The fan-out check | `failure_modes.py` | `fanout_check` | 18 |
| 4.14 | A filter in a LEFT JOIN's ON clause that filters nothing | `failure_modes.py` | `left_join_filter_check` | 24 |
| 4.15 | The grain check | `failure_modes.py` | `grain_check` | 15 |
| 4.16 | Reconciling with finance's closed totals | `failure_modes.py` | `reconcile` | 20 |
| 4.17 | The run_sql tool with every guard | `tools.py` | `guarded_run_sql` | 22 |
| 4.18 | Switching guards on and off | `agent.py` | `Guards` | 21 |

Not printed, but in the repo:

- `short_values`, `table_terms`, `join_tables` and `shortest_path` in
  `schema_linking.py`, the helpers behind listings 4.1 to 4.3.
- `read_only_problems`, `name_problems`, `column_problems`,
  `source_columns`, `column_problem`, `suggest` and `explain` in
  `checks.py`. The chapter quotes the READ_STATEMENTS, WRITE_NODES
  and FILE_FUNCTIONS lists as snippets, and the rule at the top of
  the file: a check blocks only when it is certain.
- `execute` in `sandbox.py`, the same timer and fetch as before, on
  the sandbox connection.
- `column_hint`, `table_hint`, `type_hint`, `text_filters`,
  `filter_values` and `uses_a_try` in `repair.py`.
- `conjuncts`, `constant_filters`, `join_edges`, `repeats`,
  `summed_aliases`, `pins`, `left_join_pins`, `source_names`,
  `single_number`, `asked_period` and `trusted_total` in
  `failure_modes.py`.
- `after_checks` in `tools.py`, which runs the four failure-mode
  checks on a clean result.
- `start_session`, `use_run_sql`, `choose_hint` and the trace
  formatters in `agent.py`.
- `ask.py`, `break_queries.py` and `scorecard.py`, the scripts the
  chapter runs.
