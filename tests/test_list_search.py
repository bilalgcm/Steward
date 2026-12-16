"""Tests for list_notes, search_notes and the tool tables. Run with: pytest"""

import pytest

from steward.tools import TOOL_SCHEMAS, TOOLS, list_notes, search_notes


def test_lists_every_note():
    notes = list_notes()
    assert "Projects/Half marathon.md" in notes
    assert notes == sorted(notes)


def test_lists_one_folder():
    assert list_notes("Recipes") == ["Recipes/Fiskesuppe.md"]


def test_list_outside_the_vault_is_refused():
    with pytest.raises(ValueError):
        list_notes("..")


def test_search_ignores_case_and_points_at_the_line():
    hits = search_notes("FLØTE")
    assert hits and all("fløte" in hit["text"].lower() for hit in hits)
    assert hits[0]["path"] == "Recipes/Fiskesuppe.md"
    assert hits[0]["line"] >= 1


def test_search_without_matches_is_empty():
    assert search_notes("zzz-not-in-any-note") == []


def test_every_schema_has_a_function():
    assert {schema["name"] for schema in TOOL_SCHEMAS} == set(TOOLS)
