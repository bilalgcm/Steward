"""Tests for long-term memory (memory.md) and short-term memory (the history limit)."""

import json

import pytest

from steward import chat, memory
from steward.tools import TOOL_SCHEMAS, TOOLS


@pytest.fixture(autouse=True)
def memory_file(tmp_path, monkeypatch):
    """Use a throwaway memory file, so the tests never touch the real memory.md."""
    path = tmp_path / "memory.md"
    monkeypatch.setattr(memory, "MEMORY_FILE", path)
    return path


# --- long term ---

def test_starts_empty():
    assert memory.load_memory() == []
    assert "nothing" in memory.memory_as_text()


def test_remember_saves_the_fact_with_a_date(memory_file):
    memory.remember("Prefers answers in Norwegian")
    (fact,) = memory.load_memory()
    assert fact.endswith(": Prefers answers in Norwegian")
    assert fact[:4].isdigit()
    assert memory_file.read_text(encoding="utf-8").startswith("- ")


def test_memory_survives_a_new_session():
    """A new session is a new, empty history. The fact must still reach the model."""
    memory.remember("Runs on Sundays")
    assert "Runs on Sundays" in chat.instructions()


def test_same_fact_is_not_saved_twice():
    memory.remember("Runs on Sundays")
    assert memory.remember("runs on  sundays") == "Already remembered."
    assert len(memory.load_memory()) == 1


def test_forget_removes_only_that_fact():
    memory.remember("Runs on Sundays")
    memory.remember("Works from home on Fridays")
    memory.forget("Runs on Sundays")
    (fact,) = memory.load_memory()
    assert "Fridays" in fact


def test_forget_unknown_fact_fails():
    with pytest.raises(LookupError):
        memory.forget("Never said this")


def test_bad_facts_are_refused():
    with pytest.raises(ValueError):
        memory.remember("   ")
    with pytest.raises(ValueError):
        memory.remember("x" * (memory.MAX_FACT_LENGTH + 1))


def test_memory_has_a_size_limit():
    for number in range(memory.MAX_FACTS):
        memory.remember(f"Fact number {number}")
    with pytest.raises(ValueError):
        memory.remember("One too many")


def test_a_fact_is_always_one_line():
    memory.remember("First line\nsecond line")
    assert len(memory.load_memory()) == 1


def test_the_model_can_reach_the_memory_tools():
    assert {"remember", "forget"} <= set(TOOLS)
    assert {schema["name"] for schema in TOOL_SCHEMAS} == set(TOOLS)


def test_remember_through_the_loop_needs_no_approval():
    asked = []
    call = {"call_id": "c1", "name": "remember", "arguments": json.dumps({"fact": "Likes short answers"})}
    result = json.loads(chat.run_tool(call, approve=lambda preview: asked.append(preview) or False))
    assert result.startswith("Remembered")
    assert asked == []


# --- short term ---

def fake_model(history):
    return {"text": "ok", "tool_calls": [], "items": [{"role": "assistant", "content": "ok"}]}


def test_history_keeps_only_the_newest_turns():
    history = []
    for number in range(chat.MAX_TURNS + 5):
        chat.answer(history, f"Question {number}", model=fake_model)
    questions = [item["content"] for item in history if chat.is_question(item)]
    assert len(questions) == chat.MAX_TURNS
    assert questions[0] == "Question 5"
    assert questions[-1] == f"Question {chat.MAX_TURNS + 4}"


def test_trim_cuts_right_before_a_question(monkeypatch):
    monkeypatch.setattr(chat, "MAX_TURNS", 1)
    history = [
        {"role": "user", "content": "old"},
        {"type": "function_call", "call_id": "c1", "name": "list_notes", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "c1", "output": "[]"},
        {"role": "assistant", "content": "old answer"},
        {"role": "user", "content": "new"},
    ]
    chat.trim(history)
    assert history == [{"role": "user", "content": "new"}]
