# Chapter 3: Connect the agent to real company data

Chapter 2's agent read raw tables through one shared connection. This
chapter connects it to Kora's data properly:

- The raw warehouse and a semantic model are two tools the agent can
  call ([`sources.py`](end/sources.py)).
- The semantic model defines each measure once, in
  [`semantic_model.yaml`](end/semantic_model.yaml). The agent asks for
  "net revenue, North, last quarter" by name, and
  [`semantic.py`](end/semantic.py) writes the SQL.
- The semantic model is also served by a real MCP server
  ([`mcp_server.py`](end/mcp_server.py)), and the agent calls it
  through an MCP client ([`mcp_tools.py`](end/mcp_tools.py)).
- Queries can run as one shared service account, or on behalf of the
  person asking ([`identity.py`](end/identity.py),
  [`connections.py`](end/connections.py)). On their behalf,
  Amara sees North only, Tomas West only, and Grace and Dayo every
  region. The region rule is applied at the data source from a
  verified token, never by the model.
- [`token_cache.py`](end/token_cache.py) has a token cache with a bug
  that hands Amara's data to Tomas, and the fix.

Everything runs on your laptop. No cloud account is needed.

## Before you start

From the repo root, with your virtual environment active:

```bash
pip install -r requirements-dev.txt
python scripts/setup_kora.py
```

Your `.env` needs `KORA_SIGNING_KEY`, which signs the local sign-in
and data tokens. Copy the line from [`.env.example`](../.env.example)
if your `.env` doesn't have it yet. It also needs your model provider
settings, as in chapter 2.

## Ask a question

```bash
python ch03/end/ask.py "What was North's revenue last quarter?"
python ch03/end/ask.py --as amara --mode obo --trace \
    "What was North's revenue last quarter?"
python ch03/end/ask.py --as tomas --mode obo --trace \
    "What was North's revenue last quarter?"
python ch03/end/ask.py --as tomas --mode obo --via mcp --trace \
    "What was North's revenue last quarter?"
```

- `--as amara|tomas|grace|dayo` says who is asking.
- `--mode service` (the default) runs every query as the service
  account. `--mode obo` runs them on behalf of the person, and needs
  `--as`.
- `--via direct` (the default) calls the tools in the same process.
  `--via mcp` starts the MCP server and calls the semantic model
  through it.
- `--buggy-cache` uses the broken token cache, already holding a
  token from someone who asked a moment earlier.
- `--trace` prints every step, and who each query ran as.
- `--json`, `--provider` and `--max-turns` work as in chapter 2.

## The experiments

```bash
python ch03/end/who_sees_what.py --runs 3
python ch03/end/who_sees_what.py --buggy-cache
python ch03/end/compare_sources.py --runs 3
```

[`who_sees_what.py`](end/who_sees_what.py) asks Amara's, Tomas's and
Grace's questions in both modes and marks every answer PASS, LEAK,
WRONG or NO_ANSWER. [`compare_sources.py`](end/compare_sources.py)
asks chapter 2's hard questions with raw SQL only, then with the
semantic model only. Add `--via mcp` to either to
go through the MCP server. Results are saved in `ch03/end/results/`,
which git ignores.

## Start the MCP server on its own

```bash
python ch03/end/mcp_server.py
python ch03/end/mcp_server.py --require-token
```

It speaks MCP over stdin and stdout, so it sits and waits for a
client. Any MCP client can start it with one of the commands above.
Press Ctrl+C to stop it.

## Tests

```bash
pytest ch03/end/tests
pytest -m live ch03/end/tests/test_live.py
```

The first runs without a key or a network, using a fake model. The
second asks a real model one question and costs a little.

## start/ and end/

[`end/`](end/) is the finished code. [`start/`](start/) is the same
code with the functions you write in the chapter replaced by TODOs.
Don't edit `start/` by hand. It is built from `end/` and
[`start_stubs.toml`](start_stubs.toml):

```bash
python scripts/make_start.py ch03
```

The listings the chapter prints are in [`LISTINGS.md`](LISTINGS.md).
