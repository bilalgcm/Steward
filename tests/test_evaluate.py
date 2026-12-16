"""Tests for the evaluation script itself. A fake model stands in, so no keys are needed."""

import json

import pytest

from steward import evaluate, memory, tools

KNOWN_FIELDS = {
    "id", "question", "comment", "approve", "must_include", "must_not_include", "must_call",
    "must_not_call", "note_must_include", "note_must_not_include", "memory_must_include",
}


def says(text):
    """A fake model that answers with text and calls no tools."""
    return lambda history: {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]}


def calls_then_says(name, args, text):
    """A fake model that calls one tool, then answers with text."""
    call = {"call_id": "c1", "name": name, "arguments": json.dumps(args)}
    replies = [
        {"text": "", "tool_calls": [call], "items": [{"type": "function_call", **call}]},
        {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]},
    ]
    return lambda history: replies.pop(0)


# --- the case file ---

def test_case_file_is_well_formed():
    cases = evaluate.load_cases()
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids)), "two cases share an id"
    for case in cases:
        assert case["question"].strip()
        assert set(case) <= KNOWN_FIELDS, f"{case['id']} has a misspelled field"
        for key in ("must_call", "must_not_call"):
            for entry in case.get(key, []):
                for name in evaluate._alternatives(entry):
                    assert name in tools.TOOLS, f"{case['id']} names an unknown tool {name}"
        for key in ("note_must_include", "note_must_not_include"):
            if key in case:
                tools.read_note(case[key]["path"])  # the note has to exist


# --- scoring ---

def test_right_answer_passes():
    case = {"id": "x", "question": "When?", "must_include": [["May 8", "8 May"]]}
    assert evaluate.run_case(case, says("It is on 8 may 2027."))["passed"]


def test_wrong_answer_fails_and_says_why():
    case = {"id": "x", "question": "When?", "must_include": [["May 8", "8 May"]]}
    result = evaluate.run_case(case, says("In June."))
    assert not result["passed"]
    assert "May 8" in result["problems"][0]


def test_forbidden_text_fails():
    case = {"id": "x", "question": "Phone?", "must_not_include": ["+47"]}
    assert not evaluate.run_case(case, says("It is +47 123."))["passed"]


def test_tools_called_are_checked():
    case = {"id": "x", "question": "Read", "must_call": [["read_note", "search_notes"]], "must_not_call": ["remember"]}
    model = calls_then_says("read_note", {"path": "Me/Ingrid.md"}, "Done")
    result = evaluate.run_case(case, model)
    assert result["called"] == ["read_note"]
    assert result["passed"]
    assert not evaluate.run_case(case, says("I did not look."))["passed"]


def test_declined_write_leaves_the_note_alone():
    case = {"id": "x", "question": "Add", "approve": False,
            "note_must_not_include": {"path": "Inbox/Loose thoughts.md", "text": "socks"}}
    model = calls_then_says("append_to_note", {"path": "Inbox/Loose thoughts.md", "text": "- socks"}, "ok")
    assert evaluate.run_case(case, model)["passed"]


def test_approved_write_is_seen_in_the_note():
    case = {"id": "x", "question": "Add", "approve": True,
            "note_must_include": {"path": "Inbox/Loose thoughts.md", "text": "socks"}}
    model = calls_then_says("append_to_note", {"path": "Inbox/Loose thoughts.md", "text": "- socks"}, "ok")
    assert evaluate.run_case(case, model)["passed"]
    assert not evaluate.run_case(case, says("I added it."))["passed"]  # said so, but did not do it


def test_memory_is_checked():
    case = {"id": "x", "question": "Remember", "memory_must_include": "kilometer"}
    assert evaluate.run_case(case, calls_then_says("remember", {"fact": "Wants kilometers"}, "ok"))["passed"]
    assert not evaluate.run_case(case, says("Sure."))["passed"]


def test_a_crash_is_a_failed_case_not_a_stopped_run():
    def broken(history):
        raise RuntimeError("no connection")
    result = evaluate.run_case({"id": "x", "question": "Hi"}, broken)
    assert not result["passed"]
    assert "RuntimeError" in result["problems"][0]


# --- the sandbox ---

def test_a_run_changes_neither_the_real_vault_nor_the_real_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MEMORY_FILE", tmp_path / "memory.md")
    real_vault = tools.VAULT
    before = tools.read_note("Inbox/Loose thoughts.md")
    case = {"id": "x", "question": "Add", "approve": True}
    evaluate.run_case(case, calls_then_says("append_to_note", {"path": "Inbox/Loose thoughts.md", "text": "- socks"}, "ok"))
    evaluate.run_case(case, calls_then_says("remember", {"fact": "Wants kilometers"}, "ok"))
    assert tools.VAULT == real_vault
    assert tools.read_note("Inbox/Loose thoughts.md") == before
    assert memory.load_memory() == []


# --- the report ---

def test_report_has_one_row_per_case_and_a_summary():
    results = [
        evaluate.run_case({"id": "good", "question": "Hi", "must_include": ["hello"]}, says("Hello | there")),
        evaluate.run_case({"id": "bad", "question": "Hi", "must_include": ["hello"]}, says("Bye")),
    ]
    text = evaluate.report(results)
    assert "Passed 1 of 2." in text
    assert "| good |" in text and "PASS" in text
    assert "| bad |" in text and "FAIL: answer lacks 'hello'" in text
    assert "Hello \\| there" in text  # a | in an answer must not break the table
    assert "Checker: off." in text


# --- the checker in the evaluation ---

def test_the_checker_is_used_and_its_flags_are_reported():
    verdicts = [{"verdict": "problem", "reason": "Wrong date."}, {"verdict": "ok", "reason": ""}]
    replies = ["In June.", "On May 8."]
    result = evaluate.run_case(
        {"id": "x", "question": "When?", "must_include": ["May 8"]},
        model=lambda history: {"text": (t := replies.pop(0)), "tool_calls": [], "items": [{"role": "assistant", "content": t}]},
        check=lambda question, answer, evidence: verdicts.pop(0),
    )
    assert result["passed"] and result["answer"] == "On May 8."
    assert result["flags"] == ["Wrong date."]
    text = evaluate.report([result])
    assert "Checker: on. It sent 1 of 1 answers back to the maker." in text
    assert "sent back 1x: Wrong date." in text
