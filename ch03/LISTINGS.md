# Chapter 3 listings

The planned listings in the order the chapter teaches them: data
sources as tools, then MCP, then the semantic model, then
on-behalf-of, then the token cache. Every listing is cut from
[`ch03/end/`](end/), and a `# Listing 3.N` comment marks where each one
starts in the code. The marker itself is not printed.

Line counts are the printed lines: the code plus the comments directly
above and inside it, which become #A annotations in the book. Every
line is 76 characters or fewer, and no listing is over 40 lines.

| Listing | Section | What it shows | File | Function or name | Lines |
| --- | --- | --- | --- | --- | --- |
| 3.1 | 3.1 | The raw warehouse as a tool, chapter 2's run_sql wrapped | [`sources.py`](end/sources.py) | `WarehouseSource` | 22 |
| 3.2 | 3.1 | The semantic model tool, its schema built from the YAML | [`sources.py`](end/sources.py) | `semantic_tool` | 39 |
| 3.3 | 3.1 | One shared service account that sees everything | [`connections.py`](end/connections.py) | `ServiceAccountConnection` | 14 |
| 3.4 | 3.3 | The MCP server's tool, with and without a token | [`mcp_server.py`](end/mcp_server.py) | `query_semantic_model` | 20 |
| 3.5 | 3.3 | Calling a tool over MCP, the token added by our code | [`mcp_tools.py`](end/mcp_tools.py) | `McpConnection.run` | 19 |
| 3.6 | 3.4 | Compiling a request to SQL, with the access rule added | [`semantic.py`](end/semantic.py) | `compile_query` | 31 |
| 3.7 | 3.5 | Signing in and checking a token | [`identity.py`](end/identity.py) | `sign_in`, `verify` | 36 |
| 3.8 | 3.5 | The on-behalf-of exchange | [`identity.py`](end/identity.py) | `exchange_on_behalf_of` | 20 |
| 3.9 | 3.5 | Querying as the person asking | [`connections.py`](end/connections.py) | `OnBehalfOfConnection` | 16 |
| 3.10 | 3.6 | The broken token cache, keyed on audience and scope | [`token_cache.py`](end/token_cache.py) | `NaiveTokenCache` | 20 |
| 3.11 | 3.6 | The fixed token cache, keyed on the person too | [`token_cache.py`](end/token_cache.py) | `TokenCache` | 32 |

Listing 3.5 is one method of `McpConnection`, so its marker sits
inside the class, above `run`.

Not printed, but in the repo:

- [`semantic_model.yaml`](end/semantic_model.yaml), the model itself.
  The chapter shows the `net_revenue` measure and the `invoices` fact
  from it, as a snippet.
- `check_names`, `where_clause` and `fact_query` in
  [`semantic.py`](end/semantic.py), the helpers behind listing 3.6.
  `where_clause` is where the region rule is added, and the chapter
  quotes those few lines.
- `SemanticModelSource` in [`sources.py`](end/sources.py), which runs
  the compiled SQL with bound parameters, the same way chapter 2's
  run_sql runs SQL.
- `encode`, `read_claims` and `find_person` in
  [`identity.py`](end/identity.py).
- `open_connection` in [`connections.py`](end/connections.py) and
  `build_server` in [`mcp_server.py`](end/mcp_server.py), the wiring
  between the pieces.
- [`agent.py`](end/agent.py), [`models.py`](end/models.py),
  [`answer.py`](end/answer.py) and [`tools.py`](end/tools.py), copied
  from chapter 2 with small changes, and [`ask.py`](end/ask.py).
- [`who_sees_what.py`](end/who_sees_what.py),
  [`compare_sources.py`](end/compare_sources.py) and
  [`scoring.py`](end/scoring.py), the experiments. Sections 3.4 to
  3.6 quote their output, not their code.
