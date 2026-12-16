"""Tests for read_note. Run with: pytest"""

import pytest

from steward.tools import read_note


def test_reads_a_note_that_exists():
    text = read_note("Projects/Half marathon.md")
    assert text.startswith("# Half marathon")
    assert "1:55" in text


def test_reads_a_note_with_norwegian_letters():
    text = read_note("Recipes/Fiskesuppe.md")
    assert "fløte" in text


def test_missing_note_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        read_note("Projects/Does not exist.md")


def test_path_outside_the_vault_is_refused():
    with pytest.raises(ValueError):
        read_note("../README.md")


def test_absolute_path_is_refused():
    with pytest.raises(ValueError):
        read_note("/etc/hosts")
