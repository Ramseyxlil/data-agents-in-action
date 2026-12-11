"""Checks for queries that run cleanly and still give a wrong number.

Each check looks for one known way to be wrong:

- fanout_check: a join that repeats rows, so a SUM counts some twice.
- left_join_filter_check: a filter in a LEFT JOIN's ON clause, which
  keeps every row it seems to filter out.
- keyless_join_check: a table joined with no key, only filters, so
  its rows are attached to every row before it and summed again and
  again.
- grain_check: a table too coarse for the question, like a quarterly
  table asked about a week.
- reconcile: compares a revenue answer with finance's closed totals.
  It is the only check that can catch a number that is simply wrong,
  and only for a region and period finance has closed.

Choosing the wrong table (orders when finance means invoices) has no
check here. Nothing in the SQL says which table the business means.
"""

import re

import sqlglot
from sandbox import run
from sqlglot import exp

# Rows against distinct combinations of some columns. Different
# counts mean the columns don't pick out one row, so a join on them
# repeats rows.
UNIQUE_SQL = """
    SELECT COUNT(*),
           (SELECT COUNT(*) FROM (SELECT DISTINCT {columns} FROM "{table}"))
    FROM "{table}"
"""

# Tables with one row per period, not per event, and that period.
GRAINS = {
    "finance_closed_totals": "quarter", "targets": "quarter",
    "commission_earned": "month", "partner_sales": "month",
}
# Finest first. A question can't be answered from a coarser table.
ORDER = ["day", "week", "month", "quarter", "year"]
QUESTION_GRAINS = [
    ("day", r"\b(day|daily|yesterday|today)\b"),
    ("week", r"\b(week|weekly|weeks)\b"),
    ("month", r"\b(month|monthly|months)\b"),
]

REGIONS = ("North", "South", "East", "West", "Online")
# Words that mean the answer is not a plain revenue total.
NOT_A_TOTAL = r"\b(change|target|against|growth|percent|share|vs)\b"
# The same idea for result column names, like target_revenue. A
# period column, like max_quarter, is never the total either.
NOT_TOTALS = ("change", "target", "growth", "pct", "percent", "share",
              "year", "quarter", "month", "week")
# Closed quarters, newest first.
CLOSED_SQL = """
    SELECT fiscal_year, fiscal_quarter, SUM(net_revenue)
    FROM finance_closed_totals WHERE region = '{region}'
    GROUP BY ALL ORDER BY fiscal_year DESC, fiscal_quarter DESC
"""


def parse(sql):
    """The query's tree, or None if it doesn't parse."""
    try:
        return sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError:
        return None


def aliases(tree):
    """Alias -> real table, for tables (not CTEs or subqueries)."""
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    return {t.alias_or_name: t.name for t in tree.find_all(exp.Table)
            if isinstance(t.this, exp.Identifier) and t.name not in ctes}


def conjuncts(condition):
    """The parts of a condition joined by AND. An OR stays whole."""
    if isinstance(condition, exp.Paren):
        return conjuncts(condition.this)
    if isinstance(condition, exp.And):
        return conjuncts(condition.this) + conjuncts(condition.expression)
    return [] if condition is None else [condition]


def constant_filters(select):
    """Alias -> columns set equal to a constant, like f.region = 'North'."""
    where = select.args.get("where")
    parts = conjuncts(where.this if where else None)
    for join in select.args.get("joins") or []:
        parts += conjuncts(join.args.get("on"))
    found = {}
    for part in parts:
        if not isinstance(part, exp.EQ):
            continue
        for column, other in ((part.this, part.expression),
                              (part.expression, part.this)):
            if isinstance(column, exp.Column) and \
                    isinstance(other, exp.Literal):
                found.setdefault(column.table, set()).add(column.name)
    return found


def join_edges(select):
    """(new alias, alias -> its ON key columns, aliases before) per join."""
    source = select.args.get("from_")
    before = {source.this.alias_or_name} if source else set()
    edges = []
    for join in select.args.get("joins") or []:
        new, keys = join.this.alias_or_name, {}
        for part in conjuncts(join.args.get("on")):
            pair = [part.this, part.expression]
            if isinstance(part, exp.EQ) and all(
                    isinstance(side, exp.Column) for side in pair):
                for column in pair:
                    keys.setdefault(column.table, set()).add(column.name)
        if new in keys and len(keys) > 1:
            edges.append((new, keys, set(before)))
        before.add(new)
    return edges


def repeats(table, columns, db_path):
    """(rows, distinct) if rows repeat on these columns, else None."""
    listed = ", ".join(f'"{column}"' for column in columns)
    result = run(UNIQUE_SQL.format(table=table, columns=listed), db_path)
    if result["error"] is not None:
        return None
    rows, distinct = result["rows"][0]
    return (rows, distinct) if rows != distinct else None


# Listing 4.8: finding joins that repeat rows
def inflating_joins(tree, names, db_path):
    """(table, key, rows, distinct, repeated aliases) per bad join."""
    found = []
    for select in tree.find_all(exp.Select):
        fixed = constant_filters(select)
        for new, keys, before in join_edges(select):
            for alias, columns in keys.items():
                if alias not in names:
                    continue          # a CTE or subquery: can't tell
                # A table is checked on all its join keys at once, plus
                # columns pinned to a constant: unique on (year,
                # quarter, region) with region = 'North' repeats nothing.
                key = sorted(columns | fixed.get(alias, set()))
                counts = repeats(names[alias], key, db_path)
                # Repeats on the new side repeat every row joined so
                # far. Repeats on an old side repeat the new table's.
                hit = before if alias == new else {new}
                if counts:
                    found.append((names[alias], ", ".join(key),
                                  *counts, hit))
    return found


def summed_aliases(tree, names):
    """Alias -> aggregate, for SUM, AVG or plain COUNT of a column."""
    found = {}
    for agg in tree.find_all(exp.Sum, exp.Avg, exp.Count):
        if agg.find(exp.Distinct) or agg.find(exp.Star):
            continue                # COUNT(DISTINCT x) can't be inflated
        for column in agg.find_all(exp.Column):
            if column.table in names:
                found.setdefault(column.table, agg.sql())
    return found


def fanout_check(sql, db_path):
    """Warn when a join repeats the rows an aggregate adds up."""
    tree = parse(sql)
    if tree is None:
        return []
    names = aliases(tree)
    summed = summed_aliases(tree, names)
    warnings = []
    for table, column, rows, distinct, hit in (
            inflating_joins(tree, names, db_path) if summed else []):
        for alias in sorted(hit & set(summed)):
            warnings.append(
                f"Possible fan-out: {table} has {rows:,} rows but "
                f"{distinct:,} distinct {column}, so joining on it "
                f"repeats {names[alias]} rows and {summed[alias]} "
                f"counts some of them more than once. Aggregate "
                f"{table} per {column} first, or drop the join.")
    return warnings


def pins(part, alias):
    """True for a comparison of one alias column to a constant."""
    columns = list(part.find_all(exp.Column))
    return (isinstance(part, exp.Predicate)
            and part.find(exp.Literal) is not None
            and len(columns) == 1 and columns[0].table == alias)


def left_join_pins(select):
    """(condition, right alias, left aliases) per LEFT JOIN constant."""
    source = select.args.get("from_")
    left = {source.this.alias_or_name} if source else set()
    found = []
    for join in select.args.get("joins") or []:
        right = join.this.alias_or_name
        if join.side == "LEFT":
            for part in conjuncts(join.args.get("on")):
                if pins(part, right):
                    found.append((part.sql(dialect="duckdb"), right,
                                  set(left)))
        left.add(right)
    return found


def source_names(select):
    """Alias -> real table name for the tables in one SELECT's FROM."""
    sources = [select.args.get("from_")] + \
        (select.args.get("joins") or [])
    return {s.this.alias_or_name: s.this.name for s in sources
            if s is not None and isinstance(s.this, exp.Table)}


def used_elsewhere(select, join):
    """Aliases with a column anywhere in select outside join's ON."""
    on = join.args.get("on")
    own = {id(c) for c in on.find_all(exp.Column)} if on else set()
    used = set()
    # CTE bodies are other SELECTs with their own aliases, so skip
    # them. Anything else counts, even a subquery: seeing an alias
    # used where it isn't can only keep the check quiet.
    for column in select.walk(prune=lambda n: isinstance(n, exp.With)):
        if isinstance(column, exp.Column) and id(column) not in own:
            used.add(column.table)
    return used


def left_join_filter_check(sql):
    """Warn when a LEFT JOIN's ON holds a filter that removes nothing."""
    tree = parse(sql)
    warnings = []
    for select in tree.find_all(exp.Select) if tree else []:
        joins = {j.this.alias_or_name: j
                 for j in select.args.get("joins") or []}
        aggregated = {c.table for e in select.expressions
                      for agg in e.find_all(exp.AggFunc)
                      for c in agg.find_all(exp.Column)}
        for condition, right, left in left_join_pins(select):
            # Only a table joined just to filter is sure to be wrong.
            # If its columns show up anywhere else, it is a source of
            # values, and the condition may pick the right row.
            hit = sorted(aggregated & left)
            if right in used_elsewhere(select, joins[right]) or not hit:
                continue
            table = source_names(select).get(hit[0], hit[0])
            warnings.append(
                f"The condition {condition} is in the ON clause of a "
                f"LEFT JOIN, so it doesn't remove any {table} rows. "
                f"Every row is still summed. Move it to WHERE, or use "
                f"an inner JOIN.")
    return list(dict.fromkeys(warnings))


def links(part, alias):
    """True if a condition may tie alias to another table."""
    tables = {column.table for column in part.find_all(exp.Column)}
    # An unqualified column could belong to either side, so it counts
    # as a link. Any predicate links, not just =, so a BETWEEN on a
    # date range does too.
    return "" in tables or (alias in tables and len(tables) > 1)


def keyless_joins(select, names):
    """(alias, earlier aliases) per ON join to a real table that no
    condition ties to an earlier table."""
    source = select.args.get("from_")
    earlier = [source.this.alias_or_name] if source else []
    found = []
    for join in select.args.get("joins") or []:
        alias, on = join.this.alias_or_name, join.args.get("on")
        # A comma join or CROSS JOIN has no ON. FROM actual, goal with
        # two one-row CTEs is right, so those are left alone.
        if on is not None and alias in names and not any(
                links(part, alias) for part in conjuncts(on)):
            found.append((alias, list(earlier)))
        earlier.append(alias)
    return found


def aggregate_of(select, alias):
    """The first SUM, AVG or COUNT in the select list over alias."""
    for expression in select.expressions:
        found = summed_aliases(expression, {alias})
        if alias in found:
            return found[alias]
    return None


def listed(names):
    """'a', 'a and b', or 'a, b and c'."""
    return names[0] if len(names) == 1 else \
        ", ".join(names[:-1]) + " and " + names[-1]


# Listing 4.9: a join with no key
def keyless_join_check(sql):
    """Warn when a joined table has no key, so its rows repeat."""
    tree = parse(sql)
    warnings = []
    for select in tree.find_all(exp.Select) if tree else []:
        here = source_names(select)
        # Real tables only. A CTE or subquery may be one row, and
        # attaching one row to every row repeats nothing.
        names = {a: n for a, n in aliases(tree).items()
                 if here.get(a) == n}
        for alias, earlier in keyless_joins(select, names):
            agg = aggregate_of(select, alias)
            if agg is None:
                continue      # nothing of it is added up, so no harm
            before = listed(list(dict.fromkeys(
                here.get(a, a) for a in earlier)))
            they = "it has" if len(set(earlier)) == 1 else "they have"
            warnings.append(
                f"{names[alias]} is joined to {before} with no key, "
                f"only filters, so each of its rows is attached to "
                f"every row {they}. {agg} counts it once per row. "
                f"Join it on a column they share, or total it in its "
                f"own query or CTE.")
    return list(dict.fromkeys(warnings))


def question_grain(question):
    """The finest period the question asks about, or None."""
    for grain, pattern in QUESTION_GRAINS:
        if re.search(pattern, question, re.IGNORECASE):
            return grain
    return None


def grain_check(sql, question, index):
    """Warn when a table is coarser than the period asked about."""
    asked, tree = question_grain(question), parse(sql)
    if asked is None or tree is None:
        return []
    warnings = []
    for table in dict.fromkeys(aliases(tree).values()):
        grain = GRAINS.get(table)
        if table in index["tables"] and grain and \
                ORDER.index(grain) > ORDER.index(asked):
            warnings.append(
                f"Wrong grain: {table} has one row per {grain}, but "
                f"the question asks about a {asked}. It can't answer "
                f"that. Use a table with a row per event and a date.")
    return warnings


def single_number(result):
    """The total in a one-row result, or None."""
    if result.get("error") or result.get("row_count") != 1:
        return None
    # A row can hold a total beside its target. Skip columns whose
    # names say they are something else, so the target isn't taken
    # for the total.
    numbers = [v for c, v in zip(result["columns"], result["rows"][0])
               if isinstance(v, (int, float)) and not isinstance(v, bool)
               and not any(word in c.lower() for word in NOT_TOTALS)]
    return float(numbers[-1]) if numbers else None


def asked_period(question, closed):
    """(label, quarters) the question asks about, from closed ones."""
    text = question.lower()
    if "calendar" in text:
        return None                    # finance closes fiscal periods
    if "last quarter" in text and closed:
        year, quarter, _ = closed[0]
        return f"FY{year} Q{quarter}", [(year, quarter)]
    match = re.search(r"\b(?:fy|fiscal year)\s?(\d{4})\b", text)
    if not match:
        return None
    year = int(match.group(1))
    quarter = re.search(r"\bq([1-4])\b", text)
    wanted = [int(quarter.group(1))] if quarter else [1, 2, 3, 4]
    label = f"FY{year}" + (f" Q{wanted[0]}" if quarter else "")
    return label, [(year, q) for q in wanted]


def trusted_total(question, db_path):
    """(label, total) from finance's closed totals, or None."""
    region = next((r for r in REGIONS if r in question), None)
    if region is None or "revenue" not in question.lower() or \
            re.search(NOT_A_TOTAL, question, re.IGNORECASE):
        return None
    closed = run(CLOSED_SQL.format(region=region), db_path)["rows"]
    period = asked_period(question, closed)
    if period is None:
        return None
    label, wanted = period
    totals = {(y, q): v for y, q, v in closed}
    if not all(key in totals for key in wanted):
        return None                    # not every quarter is closed yet
    return f"{region} {label}", sum(totals[key] for key in wanted)


# Listing 4.10: reconciling with finance's totals
def reconcile(result, question, db_path):
    """Compare a revenue answer with finance's closed total."""
    trusted = trusted_total(question, db_path)
    if trusted is None:
        return {"status": "no_total",
                "message": "No closed finance total covers this."}
    label, total = trusted
    found = single_number(result)
    if found is None:
        return {"status": "no_total",
                "message": "The result is not a single number."}
    if abs(found - total) < 0.005:
        return {"status": "match",
                "message": f"Matches finance's closed total for "
                           f"{label}: {total:,.2f}."}
    return {"status": "mismatch",
            "message": f"Finance's closed total for {label} is "
                       f"{total:,.2f}, but this query gives "
                       f"{found:,.2f}. Check the table and filters "
                       f"against how finance counts revenue."}
