"""SQL the model really wrote, copied exactly from saved scorecards.

Every string here came from the saved run
ch04/end/results/scorecard_20261211_173126.json. Tests use these
instead of made-up queries, so each fix is proved on the query that
showed the bug. Results files stay out of git, so the strings live
here.
"""

# h2, guards on, run 1, first query: t is targets in a CTE body and
# region_targets in the outer SELECT.
H2_ALIAS_REUSED = (
    "WITH last_quarter AS (\n"
    "  SELECT fiscal_year, fiscal_quarter\n"
    "  FROM fiscal_calendar\n"
    "  WHERE calendar_date = '2026-08-10'\n"
    "),\n"
    "quarter_info AS (\n"
    "  SELECT fiscal_year, fiscal_quarter\n"
    "  FROM fiscal_calendar\n"
    "  WHERE (fiscal_year, fiscal_quarter) = (\n"
    "    SELECT fiscal_year, fiscal_quarter - 1\n"
    "    FROM last_quarter\n"
    "    UNION ALL\n"
    "    SELECT fiscal_year - 1, 4\n"
    "    FROM last_quarter WHERE fiscal_quarter = 1\n"
    "  )\n"
    "  LIMIT 1\n"
    "),\n"
    "region_targets AS (\n"
    "  SELECT t.fiscal_year, t.fiscal_quarter, s.region, "
    "SUM(t.target_revenue) AS target_revenue\n"
    "  FROM targets t\n"
    "  JOIN stores s ON t.store_id = s.store_id\n"
    "  WHERE s.region = 'North'\n"
    "    AND (t.fiscal_year, t.fiscal_quarter) = (SELECT "
    "fiscal_year, fiscal_quarter FROM quarter_info)\n"
    "  GROUP BY t.fiscal_year, t.fiscal_quarter, s.region\n"
    "),\n"
    "region_actuals AS (\n"
    "  SELECT fiscal_year, fiscal_quarter, region, "
    "SUM(net_revenue) AS net_revenue\n"
    "  FROM finance_closed_totals\n"
    "  WHERE region = 'North'\n"
    "    AND (fiscal_year, fiscal_quarter) = (SELECT "
    "fiscal_year, fiscal_quarter FROM quarter_info)\n"
    "  GROUP BY fiscal_year, fiscal_quarter, region\n"
    ")\n"
    "SELECT a.fiscal_year, a.fiscal_quarter, a.region, "
    "a.net_revenue, t.target_revenue, (a.net_revenue - "
    "t.target_revenue) AS variance\n"
    "FROM region_actuals a\n"
    "JOIN region_targets t ON a.fiscal_year = t.fiscal_year AND "
    "a.fiscal_quarter = t.fiscal_quarter AND a.region = t.region;"
)

# h2, guards on, run 3, first query: the same shape, with IN in the
# CTEs.
H2_ALIAS_REUSED_IN = (
    "WITH last_quarter AS (\n"
    "  SELECT fiscal_year, fiscal_quarter\n"
    "  FROM fiscal_calendar\n"
    "  WHERE calendar_date = '2026-08-10'\n"
    "),\n"
    "quarter_info AS (\n"
    "  SELECT fiscal_year, fiscal_quarter\n"
    "  FROM fiscal_calendar\n"
    "  WHERE (fiscal_year, fiscal_quarter) = (\n"
    "    SELECT fiscal_year, fiscal_quarter - 1\n"
    "    FROM last_quarter\n"
    "    UNION ALL\n"
    "    SELECT fiscal_year - 1, 4\n"
    "    FROM last_quarter WHERE fiscal_quarter = 1\n"
    "  )\n"
    "),\n"
    "region_target AS (\n"
    "  SELECT t.fiscal_year, t.fiscal_quarter, s.region, "
    "SUM(t.target_revenue) AS target_revenue\n"
    "  FROM targets t\n"
    "  JOIN stores s ON t.store_id = s.store_id\n"
    "  WHERE s.region = 'North'\n"
    "    AND (t.fiscal_year, t.fiscal_quarter) IN (SELECT "
    "fiscal_year, fiscal_quarter FROM quarter_info)\n"
    "  GROUP BY t.fiscal_year, t.fiscal_quarter, s.region\n"
    "),\n"
    "region_actual AS (\n"
    "  SELECT fiscal_year, fiscal_quarter, region, "
    "SUM(net_revenue) AS net_revenue\n"
    "  FROM finance_closed_totals\n"
    "  WHERE region = 'North'\n"
    "    AND (fiscal_year, fiscal_quarter) IN (SELECT "
    "fiscal_year, fiscal_quarter FROM quarter_info)\n"
    "  GROUP BY fiscal_year, fiscal_quarter, region\n"
    ")\n"
    "SELECT a.fiscal_year, a.fiscal_quarter, a.region, "
    "a.net_revenue, t.target_revenue, (a.net_revenue - "
    "t.target_revenue) AS variance\n"
    "FROM region_actual a\n"
    "JOIN region_target t ON a.fiscal_year = t.fiscal_year AND "
    "a.fiscal_quarter = t.fiscal_quarter AND a.region = t.region;"
)

# h2, guards on, run 2: the final answer's text. The gap in it is
# right, but the number field holds the actual revenue.
H2_RIGHT_IN_TEXT = (
    "North achieved $1,586,295.63 in net revenue last quarter, "
    "which was $49,060.68 below its target of $1,635,356.31."
)

# h4, guards on, run 1, first query: blocked by EXPLAIN for an
# ambiguous fiscal_week_start. A true block.
H4_AMBIGUOUS = (
    "WITH last_week AS (\n"
    "  SELECT fiscal_week_start\n"
    "  FROM fiscal_calendar\n"
    "  WHERE calendar_date = '2026-08-10'\n"
    "),\n"
    "week_dates AS (\n"
    "  SELECT calendar_date\n"
    "  FROM fiscal_calendar, last_week\n"
    "  WHERE fiscal_week_start = last_week.fiscal_week_start\n"
    "),\n"
    "this_week_revenue AS (\n"
    "  SELECT SUM(o.revenue) AS revenue\n"
    "  FROM orders o\n"
    "  JOIN stores s ON o.store_id = s.store_id\n"
    "  WHERE s.region = 'North'\n"
    "    AND o.order_date IN (SELECT calendar_date FROM "
    "week_dates)\n"
    "    AND o.status = 'completed'\n"
    "),\n"
    "prev_week_start AS (\n"
    "  SELECT fiscal_week_start AS prev_week_start\n"
    "  FROM fiscal_calendar\n"
    "  WHERE calendar_date = (SELECT MIN(calendar_date) FROM "
    "week_dates) - INTERVAL 1 DAY\n"
    "),\n"
    "prev_week_dates AS (\n"
    "  SELECT calendar_date\n"
    "  FROM fiscal_calendar, prev_week_start\n"
    "  WHERE fiscal_week_start = prev_week_start.prev_week_start\n"
    "),\n"
    "prev_week_revenue AS (\n"
    "  SELECT SUM(o.revenue) AS revenue\n"
    "  FROM orders o\n"
    "  JOIN stores s ON o.store_id = s.store_id\n"
    "  WHERE s.region = 'North'\n"
    "    AND o.order_date IN (SELECT calendar_date FROM "
    "prev_week_dates)\n"
    "    AND o.status = 'completed'\n"
    ")\n"
    "SELECT \n"
    "  (SELECT revenue FROM this_week_revenue) AS "
    "last_week_revenue,\n"
    "  (SELECT revenue FROM prev_week_revenue) AS "
    "prev_week_revenue,\n"
    "  (SELECT revenue FROM this_week_revenue) - (SELECT revenue "
    "FROM prev_week_revenue) AS revenue_change,\n"
    "  CASE WHEN (SELECT revenue FROM prev_week_revenue) = 0 "
    "THEN NULL ELSE ROUND(100.0 * ((SELECT revenue FROM "
    "this_week_revenue) - (SELECT revenue FROM "
    "prev_week_revenue)) / (SELECT revenue FROM "
    "prev_week_revenue), 2) END AS percent_change\n"
)

# h4, guards on, run 1: the current week has no completed orders
# yet, so 0 is the right count.
H4_NO_ORDERS_YET = (
    "SELECT COUNT(*) AS order_count\n"
    "FROM orders o\n"
    "JOIN stores s ON o.store_id = s.store_id\n"
    "WHERE s.region = 'North'\n"
    "  AND o.order_date BETWEEN '2026-08-10' AND '2026-08-16'\n"
    "  AND o.status = 'completed'"
)

# h4, guards on, run 1: the same week's revenue, NULL for the same
# reason.
H4_NO_REVENUE_YET = (
    "SELECT SUM(o.revenue) AS revenue\n"
    "FROM orders o\n"
    "JOIN stores s ON o.store_id = s.store_id\n"
    "WHERE s.region = 'North'\n"
    "  AND o.order_date BETWEEN '2026-08-10' AND '2026-08-16'\n"
    "  AND o.status = 'completed'"
)

# h4, guards off, run 2, last query: s.region = 'North' sits in a
# LEFT JOIN's ON clause, so every region is summed.
H4_LEFT_JOIN_FILTER = (
    "-- Try without filtering for posted orders, in case there "
    "are no posted orders\n"
    "WITH recent_weeks AS (\n"
    "  SELECT DISTINCT fiscal_week_start AS week_start\n"
    "  FROM fiscal_calendar\n"
    "  WHERE fiscal_week_start <= DATE '2026-08-10'\n"
    "  ORDER BY week_start DESC\n"
    "  LIMIT 2\n"
    "),\n"
    "week_ranges AS (\n"
    "  SELECT week_start, week_start + INTERVAL 6 DAY AS "
    "week_end\n"
    "  FROM recent_weeks\n"
    "),\n"
    "revenue_by_week AS (\n"
    "  SELECT \n"
    "    wr.week_start,\n"
    "    SUM(o.revenue) AS revenue\n"
    "  FROM week_ranges wr\n"
    "  LEFT JOIN orders o ON o.order_date BETWEEN wr.week_start "
    "AND wr.week_end\n"
    "  LEFT JOIN stores s ON o.store_id = s.store_id AND "
    "s.region = 'North'\n"
    "  GROUP BY wr.week_start\n"
    "  ORDER BY wr.week_start DESC\n"
    ")\n"
    "SELECT week_start, revenue FROM revenue_by_week ORDER BY "
    "week_start DESC;"
)

# h1, guards off, run 1, first query: the largest year and the
# largest quarter, taken from different rows.
H1_TWO_MAXIMUMS = (
    "SELECT MAX(fiscal_year) AS max_year, MAX(fiscal_quarter) AS "
    "max_quarter FROM finance_closed_totals WHERE closed_on <= "
    "'2026-08-10'"
)

# h1, guards off, run 1, second query: the lookup for that period,
# which doesn't exist.
H1_MISSING_PERIOD = (
    "SELECT net_revenue FROM finance_closed_totals WHERE region "
    "= 'North' AND fiscal_year = 2027 AND fiscal_quarter = 4"
)

# The number field of the same answer.
H2_RIGHT_IN_TEXT_NUMBER = 1586295.63
