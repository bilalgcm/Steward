"""Tests for working on another vault than the demo vault, and for the folders that are off limits."""

import json

import pytest

from steward import chat, evaluate, tools


@pytest.fixture
def own_vault(tmp_path, monkeypatch):
    """A small made-up vault with a Private folder, standing in for someone's real one."""
    vault = tmp_path / "MyVault"
    for path, text in {
        "Me/Goals.md": "# Goals\n\nLearn Arabic.",
        "Private/Finances.md": "# Finances\n\nThe secret number is 4711.",
        "private/Health.md": "# Health\n\nSecret 4711 again.",
        "Projects/Private/Plan.md": "A nested private folder. 4711.",
        ".obsidian/workspace.md": "Obsidian's own file. 4711.",
        "CLAUDE.md": "# Rules\n\nWrite short and plain. Never delete notes.",
    }.items():
        (vault / path).parent.mkdir(parents=True, exist_ok=True)
        (vault / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(tools, "VAULT", vault.resolve())
    return vault


# --- the setting ---

def test_the_tests_run_on_the_demo_vault():
    assert tools.VAULT == tools.DEMO_VAULT


def test_empty_setting_means_the_demo_vault():
    assert tools.resolve_vault("") == tools.DEMO_VAULT
    assert tools.resolve_vault(None) == tools.DEMO_VAULT
    assert tools.resolve_vault("   ") == tools.DEMO_VAULT


def test_a_path_with_a_tilde_points_into_the_home_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert tools.resolve_vault("~/Notes") == (tmp_path / "Notes").resolve()


def test_hidden_setting_is_a_list_of_names():
    assert tools.parse_hidden("Private, Journal ,") == {"private", "journal"}
    assert tools.parse_hidden("") == set()


def test_a_missing_vault_is_reported(monkeypatch, tmp_path):
    assert tools.vault_problem() is None
    monkeypatch.setattr(tools, "VAULT", tmp_path / "nope")
    assert "does not exist" in tools.vault_problem()


def test_the_terminal_line_says_which_vault(own_vault):
    line = tools.describe_vault()
    assert "MyVault" in line and "private" in line


# --- working on another vault ---

def test_tools_work_on_the_other_vault(own_vault):
    assert "Learn Arabic" in tools.read_note("Me/Goals.md")
    assert tools.search_notes("arabic")[0]["path"] == "Me/Goals.md"


# --- off limits ---

@pytest.mark.parametrize("path", [
    "Private/Finances.md", "private/Health.md", "PRIVATE/Finances.md", "Projects/Private/Plan.md",
    "Me/../Private/Finances.md", ".obsidian/workspace.md",
])
def test_hidden_notes_cannot_be_read(own_vault, path):
    with pytest.raises(PermissionError):
        tools.read_note(path)


def test_hidden_notes_are_not_listed(own_vault):
    assert tools.list_notes() == ["CLAUDE.md", "Me/Goals.md"]
    with pytest.raises(PermissionError):
        tools.list_notes("Private")


def test_hidden_notes_are_not_searched(own_vault):
    assert tools.search_notes("4711") == []


@pytest.mark.parametrize("call", [
    lambda: tools.create_note("Private/New.md", "x"),
    lambda: tools.append_to_note("Private/Finances.md", "x"),
    lambda: tools.replace_in_note("Private/Finances.md", "4711", "0"),
    lambda: tools.preview_change("create_note", {"path": ".obsidian/New.md", "content": "x"}),
])
def test_hidden_notes_cannot_be_changed(own_vault, call):
    with pytest.raises(PermissionError):
        call()
    assert "4711" in (own_vault / "Private/Finances.md").read_text(encoding="utf-8")


def test_the_model_is_told_and_the_secret_does_not_leak(own_vault):
    call = {"call_id": "c1", "name": "read_note", "arguments": json.dumps({"path": "Private/Finances.md"})}
    result = chat.run_tool(call)
    assert "off limits" in json.loads(result)["error"]
    assert "4711" not in result


def test_the_hidden_list_can_be_changed(own_vault, monkeypatch):
    monkeypatch.setattr(tools, "HIDDEN", {"me"})
    assert "4711" in tools.read_note("Private/Finances.md")
    with pytest.raises(PermissionError):
        tools.read_note("Me/Goals.md")


# --- the vault's own rules ---

def test_the_vaults_rules_reach_the_instructions(own_vault):
    assert "Never delete notes." in chat.instructions()
    assert "Your name is still Steward" in chat.instructions()


def test_no_rules_file_adds_nothing():
    assert chat.vault_rules() == ""


def test_long_rules_are_cut(own_vault):
    (own_vault / "CLAUDE.md").write_text("x" * 50000, encoding="utf-8")
    assert len(chat.vault_rules()) < chat.MAX_VAULT_RULES + 500


# --- the evaluation stays on the demo vault ---

def test_the_evaluation_uses_the_demo_vault_even_when_another_vault_is_set(own_vault):
    with evaluate.sandbox():
        assert "1:55" in tools.read_note("Projects/Half marathon.md")
        with pytest.raises(FileNotFoundError):
            tools.read_note("Me/Goals.md")
    assert tools.VAULT == own_vault.resolve()  # and the setting is put back afterwards
