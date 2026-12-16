"""Tests for the write tools and the approval step. They run on a copy of the demo vault."""

import json
import shutil

import pytest

from steward import tools
from steward.chat import answer, run_tool

NOTE = "Projects/Half marathon.md"


@pytest.fixture(autouse=True)
def vault_copy(tmp_path, monkeypatch):
    """Point the tools at a throwaway copy, so the tests never change the real demo vault."""
    copy = tmp_path / "vault"
    shutil.copytree(tools.VAULT, copy)
    monkeypatch.setattr(tools, "VAULT", copy)
    return copy


def call(name, **args):
    return {"call_id": "call_1", "name": name, "arguments": json.dumps(args)}


def yes(preview):
    return True


def no(preview):
    return False


# --- the tools themselves ---

def test_create_note(vault_copy):
    tools.create_note("People/Kari Moen.md", "# Kari Moen\n\n**Who:** New neighbour.")
    assert (vault_copy / "People/Kari Moen.md").read_text(encoding="utf-8").startswith("# Kari Moen")


def test_create_note_in_a_new_folder(vault_copy):
    tools.create_note("Travel/Lofoten.md", "# Lofoten")
    assert (vault_copy / "Travel/Lofoten.md").is_file()


def test_create_refuses_to_overwrite():
    with pytest.raises(FileExistsError):
        tools.create_note(NOTE, "gone")
    assert "1:55" in tools.read_note(NOTE)


def test_append_keeps_the_old_text():
    before = tools.read_note(NOTE)
    tools.append_to_note(NOTE, "- Ran 18 km on December 6.")
    assert tools.read_note(NOTE) == before + "- Ran 18 km on December 6.\n"


def test_append_to_missing_note_fails():
    with pytest.raises(FileNotFoundError):
        tools.append_to_note("Projects/Nope.md", "text")


def test_replace_changes_only_that_text():
    tools.replace_in_note(NOTE, "under 1:55", "under 1:50")
    text = tools.read_note(NOTE)
    assert "under 1:50" in text and "1:55" not in text
    assert "Personal best: 2:03" in text


def test_replace_needs_exactly_one_match():
    with pytest.raises(ValueError):
        tools.replace_in_note(NOTE, "not in the note", "x")
    with pytest.raises(ValueError):
        tools.replace_in_note(NOTE, "run", "walk")  # is there many times


@pytest.mark.parametrize("path", ["../outside.md", "/tmp/outside.md", "People/notes.txt"])
def test_bad_paths_are_refused(path):
    with pytest.raises(ValueError):
        tools.create_note(path, "text")


def test_preview_shows_the_change_without_writing():
    before = tools.read_note(NOTE)
    preview = tools.preview_change("replace_in_note", {"path": NOTE, "old_text": "under 1:55", "new_text": "under 1:50"})
    assert any(line.startswith("-") and "1:55" in line for line in preview.splitlines())
    assert any(line.startswith("+") and "1:50" in line for line in preview.splitlines())
    assert tools.read_note(NOTE) == before


def test_every_write_tool_has_a_schema_and_a_function():
    assert tools.WRITE_TOOLS <= set(tools.TOOLS)
    assert {schema["name"] for schema in tools.TOOL_SCHEMAS} == set(tools.TOOLS)


# --- the approval step in the loop ---

def test_yes_writes_the_change():
    result = json.loads(run_tool(call("append_to_note", path=NOTE, text="- New line."), approve=yes))
    assert result.startswith("Done")
    assert "- New line." in tools.read_note(NOTE)


def test_no_writes_nothing_and_tells_the_model():
    before = tools.read_note(NOTE)
    result = json.loads(run_tool(call("append_to_note", path=NOTE, text="- New line."), approve=no))
    assert "declined" in result
    assert tools.read_note(NOTE) == before


def test_user_sees_the_exact_change():
    seen = []
    run_tool(call("append_to_note", path=NOTE, text="- New line."), approve=lambda p: seen.append(p) or False)
    assert "+- New line." in seen[0]


def test_invalid_change_never_reaches_the_user():
    asked = []
    result = json.loads(run_tool(call("create_note", path=NOTE, content="x"), approve=lambda p: asked.append(p) or True))
    assert "FileExistsError" in result["error"]
    assert asked == []


def test_read_tools_do_not_ask():
    asked = []
    run_tool(call("read_note", path=NOTE), approve=lambda p: asked.append(p) or True)
    assert asked == []


def test_declined_change_goes_through_the_whole_loop():
    replies = [
        {"text": "", "tool_calls": [call("append_to_note", path=NOTE, text="- X")], "items": []},
        {"text": "OK, I left the note as it was.", "tool_calls": [], "items": []},
    ]
    history = []
    text = answer(history, "Add X", model=lambda h: replies.pop(0), approve=no)
    assert text == "OK, I left the note as it was."
    assert "declined" in history[-1]["output"]
    assert "- X" not in tools.read_note(NOTE)
