"""Schema linking: the index, the picks and the reasons."""

from schema_linking import MAX_VALUES, link, schema_text, stem, words


def test_index_keeps_short_text_values_only(index):
    """Short code lists are stored. Long text columns are not."""
    stores = index["tables"]["stores"]
    assert stores["values"]["region"] == [
        "East", "North", "Online", "South", "West"]
    assert "store_name" not in stores["values"]
    assert "description" not in index["tables"]["products"]["values"]
    for info in index["tables"].values():
        for values in info["values"].values():
            assert len(values) <= MAX_VALUES


def test_index_has_foreign_keys_and_date_joins(index):
    """Join paths come from real constraints plus the calendar dates."""
    joins = index["joins"]
    assert ("orders", "store_id", "stores", "store_id") in joins
    assert ("invoices", "invoice_date", "fiscal_calendar",
            "calendar_date") in joins


def test_words_are_stemmed_and_stopwords_dropped():
    assert stem("stores") == "store"
    assert stem("categories") == "category"
    assert stem("class") == "class"
    assert words("How many stores are in the North region?") == [
        "store", "north", "region"]


def test_link_picks_stores_with_a_reason(index):
    linked = link("How many stores are in the North region?", index)
    first = next(iter(linked["tables"]))
    assert first == "stores"
    assert "'north' (region = 'North')" in linked["tables"]["stores"]


def test_link_adds_tables_needed_for_joins(index):
    """North lives in stores, so revenue tables need stores to join."""
    linked = link("What was North's revenue last quarter?", index)
    assert "invoices" in linked["tables"]
    assert linked["tables"]["stores"].startswith("joins ")


def test_link_respects_max_tables(index):
    linked = link("What was North's revenue in FY2024?", index,
                  max_tables=2)
    matched = [t for t, why in linked["tables"].items()
               if why.startswith("matches")]
    assert len(matched) == 2


def test_values_that_name_tables_do_not_count(index):
    """data_loads lists table names. It must not match every question."""
    linked = link("How many warehouses does Kora have?", index)
    assert list(linked["tables"]) == ["warehouses"]


def test_schema_text_shows_only_picked_tables_with_values(index):
    text = schema_text(link("How many orders were cancelled?", index))
    assert text.startswith("orders(order_id INTEGER")
    assert "  status values: 'cancelled', 'completed'" in text
    assert "warehouses(" not in text
