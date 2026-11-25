"""Turn a semantic-model request into SQL, with the access rule added.

A request names measures and dimensions from semantic_model.yaml:

    {"measures": ["net_revenue"],
     "group_by": ["region"],
     "filters": [{"dimension": "fiscal_year", "op": "=",
                  "value": 2027}]}

The model never writes SQL here. It can only pick names from the
YAML, and every value it sends goes into the query as a bound
parameter, never pasted into the SQL text.
"""

import textwrap
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

MODEL_PATH = Path(__file__).resolve().parent / "semantic_model.yaml"

OPERATORS = ("=", "!=", ">", ">=", "<", "<=", "in")


class SemanticError(ValueError):
    """A request the semantic model can't answer. Sent back as data."""


@dataclass
class SemanticModel:
    name: str
    description: str
    dimensions: dict
    measures: dict
    facts: dict


def load_model(path=MODEL_PATH):
    """Read semantic_model.yaml and check it hangs together."""
    with open(path, encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    model = SemanticModel(raw["name"], raw["description"],
                          raw["dimensions"], raw["measures"],
                          raw["facts"])
    # Catch mistakes in the YAML when it loads, not halfway through
    # answering someone's question.
    for name, measure in model.measures.items():
        if measure["fact"] not in model.facts:
            raise SemanticError(f"Measure {name} uses unknown fact "
                                f"{measure['fact']}.")
    for name, fact in model.facts.items():
        if "region" not in fact["dimensions"]:
            raise SemanticError(f"Fact {name} has no region, so the "
                                f"access rule can't filter it.")
        unknown = set(fact["dimensions"]) - set(model.dimensions)
        if unknown:
            raise SemanticError(f"Fact {name} maps unknown "
                                f"dimensions: {sorted(unknown)}")
    return model


def check_names(model, request):
    """Validate a request's names. Returns measures, group_by, filters."""
    if not isinstance(request, dict):
        raise SemanticError("The request must be a JSON object.")
    measures = request.get("measures") or []
    group_by = request.get("group_by") or []
    filters = request.get("filters") or []
    if not measures:
        raise SemanticError("Ask for at least one measure. Known "
                            f"measures: {sorted(model.measures)}")
    for name in measures:
        if name not in model.measures:
            raise SemanticError(f"Unknown measure {name!r}. Known "
                                f"measures: {sorted(model.measures)}")
    filter_dims = [f.get("dimension") if isinstance(f, dict) else None
                   for f in filters]
    for name in list(group_by) + filter_dims:
        if name not in model.dimensions:
            raise SemanticError(
                f"Unknown dimension {name!r}. Known dimensions: "
                f"{sorted(model.dimensions)}")
    # A measure can only be cut by dimensions its fact can reach.
    # Targets are set per quarter, so they have no week_start.
    for name in measures:
        fact = model.facts[model.measures[name]["fact"]]
        for dim in list(group_by) + filter_dims:
            if dim not in fact["dimensions"]:
                raise SemanticError(f"{name} can't be broken down or "
                                    f"filtered by {dim}.")
    return list(measures), list(group_by), list(filters)


def coerce(model, dimension, value):
    """Check a filter value fits its dimension's type, and convert it."""
    kind = model.dimensions[dimension]["type"]
    try:
        if kind == "integer" and not isinstance(value, bool):
            return int(value)
        if kind == "date":
            return date.fromisoformat(str(value))
        if kind == "string" and isinstance(value, str):
            return value
    except ValueError:
        pass
    raise SemanticError(f"{value!r} is not a valid {kind} for "
                        f"{dimension}.")


def where_clause(model, fact, filters, allowed_regions):
    """The WHERE conditions for one fact, and their parameters."""
    conditions, params = [], []
    if fact.get("where"):
        conditions.append(fact["where"])
    for item in filters:
        dim, op = item["dimension"], item.get("op", "=")
        column = fact["dimensions"][dim]
        if op not in OPERATORS:
            raise SemanticError(f"Unknown op {op!r}. Use one of "
                                f"{list(OPERATORS)}.")
        if op == "in":
            values = item.get("value")
            if not isinstance(values, list) or not values:
                raise SemanticError("op 'in' needs a list of values.")
            marks = ", ".join("?" for _ in values)
            conditions.append(f"{column} IN ({marks})")
            params += [coerce(model, dim, v) for v in values]
        else:
            conditions.append(f"{column} {op} ?")
            params.append(coerce(model, dim, item.get("value")))
    # This is the point of section 3.5. The region rule comes from the
    # connection, which got it from a verified token. It is added
    # whatever the model asked for, so no request can widen it.
    if allowed_regions is not None:
        regions = sorted(allowed_regions)
        if regions:
            marks = ", ".join("?" for _ in regions)
            conditions.append(
                f"{fact['dimensions']['region']} IN ({marks})")
            params += regions
        else:
            conditions.append("FALSE")
    return conditions, params


def fact_query(model, fact_name, measures, group_by, filters,
               allowed_regions):
    """SELECT ... for the measures that share one fact."""
    fact = model.facts[fact_name]
    columns = [f"{fact['dimensions'][dim]} AS {dim}" for dim in group_by]
    columns += [f"{model.measures[name]['expression']} AS {name}"
                for name in measures]
    # One column per line, so the SQL in a trace is easy to read.
    lines = ["SELECT " + ",\n       ".join(columns),
             f"FROM {fact['from']}"]
    lines += fact.get("joins", [])
    mine = [f for f in filters
            if f["dimension"] in fact["dimensions"]]
    conditions, params = where_clause(model, fact, mine,
                                      allowed_regions)
    if conditions:
        lines.append("WHERE " + "\n  AND ".join(conditions))
    if group_by:
        numbers = ", ".join(str(n) for n in range(1, len(group_by) + 1))
        lines.append(f"GROUP BY {numbers}")
    return "\n".join(lines), params


# Listing 3.6: compiling a request, with the access rule added
def compile_query(model, request, allowed_regions):
    """A request to (sql, params). allowed_regions None means all."""
    measures, group_by, filters = check_names(model, request)
    by_fact = {}
    for name in measures:
        by_fact.setdefault(model.measures[name]["fact"], []).append(name)

    parts, params = [], []
    for fact_name, names in by_fact.items():
        sql, fact_params = fact_query(model, fact_name, names, group_by,
                                      filters, allowed_regions)
        parts.append(sql)
        params += fact_params
    order = (f"\nORDER BY {', '.join(group_by)}" if group_by else "")
    if len(parts) == 1:
        return parts[0] + order, params

    # Measures from different facts (net revenue and target, say) are
    # added up separately, then lined up on the shared dimensions.
    # Joining the raw tables first would count rows twice.
    names = [f"f{n}" for n in range(1, len(parts) + 1)]
    ctes = ",\n".join(
        f"{name} AS (\n{textwrap.indent(sql, '    ')}\n)"
        for name, sql in zip(names, parts))
    joined = names[0]
    for name in names[1:]:
        joined += (f" FULL JOIN {name} USING ({', '.join(group_by)})"
                   if group_by else f" CROSS JOIN {name}")
    columns = ", ".join(group_by + measures)
    return (f"WITH {ctes}\nSELECT {columns}\nFROM {joined}{order}",
            params)
