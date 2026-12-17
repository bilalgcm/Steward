"""Tests for the checker and for how the loop uses its verdict. Fake models stand in for the real one."""

import json

import pytest

from steward import checker, memory
from steward.chat import CHECKER_FOUND, NOTE, answer, is_question


@pytest.fixture(autouse=True)
def empty_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MEMORY_FILE", tmp_path / "memory.md")


def text_reply(text):
    return {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]}


def tool_reply(name, arguments):
    call = {"call_id": "c1", "name": name, "arguments": json.dumps(arguments)}
    return {"text": "", "tool_calls": [call], "items": [{"type": "function_call", **call}]}


def maker(*replies):
    """A fake maker model that gives the prepared replies in order."""
    replies = list(replies)
    return lambda history: replies.pop(0)


def fake_check(*verdicts):
    """A fake checker that gives the prepared verdicts in order and remembers what it was shown."""
    verdicts = list(verdicts)
    seen = []

    def check(question, answer, evidence):
        seen.append({"question": question, "answer": answer, "evidence": evidence})
        return verdicts.pop(0)
    check.seen = seen
    return check


OK = {"verdict": "ok", "reason": ""}
PROBLEM = {"verdict": "problem", "reason": "The note says May 8, not May 9."}


# --- reading the checker's reply ---

def test_parse_ok_and_problem():
    assert checker.parse_verdict('{"verdict": "ok", "reason": ""}') == OK
    assert checker.parse_verdict('{"verdict": "problem", "reason": "Wrong date."}') == {"verdict": "problem", "reason": "Wrong date."}


def test_parse_finds_the_json_inside_other_text():
    reply = 'Here is my verdict:\n```json\n{"verdict": "problem", "reason": "Wrong date."}\n```'
    assert checker.parse_verdict(reply)["verdict"] == "problem"


@pytest.mark.parametrize("reply", ["", "looks fine to me", "{not json}", '{"verdict": "problem", "reason": ""}', "[1, 2]"])
def test_a_reply_we_cannot_read_counts_as_ok(reply):
    assert checker.parse_verdict(reply) == OK


# --- what the checker gets to see ---

def test_evidence_pairs_each_tool_call_with_its_result():
    turn = [
        {"role": "user", "content": "When is the race?"},
        {"type": "function_call", "call_id": "c1", "name": "read_note", "arguments": '{"path": "Projects/Half marathon.md"}'},
        {"type": "function_call_output", "call_id": "c1", "output": "the race is on May 8"},
    ]
    evidence = checker.gather_evidence(turn)
    assert "read_note" in evidence and "Half marathon.md" in evidence
    assert "the race is on May 8" in evidence


def test_evidence_includes_the_memory_and_says_when_no_tools_ran():
    memory.remember("Wants distances in kilometers")
    evidence = checker.gather_evidence([{"role": "user", "content": "Hi"}])
    assert "called no tools" in evidence
    assert "kilometers" in evidence


def test_long_tool_results_are_cut():
    turn = [
        {"type": "function_call", "call_id": "c1", "name": "read_note", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "c1", "output": "x" * (checker.MAX_RESULT_LENGTH + 500)},
    ]
    assert len(checker.gather_evidence(turn)) < checker.MAX_RESULT_LENGTH + 500


def test_review_sends_question_evidence_and_answer_with_its_own_instructions():
    sent = {}

    def model(history, system=None, tools="not given"):
        sent.update(prompt=history[0]["content"], system=system, tools=tools)
        return {"text": '{"verdict": "problem", "reason": "Wrong date."}', "tool_calls": [], "items": []}

    verdict = checker.review("When?", "On May 9.", "Result: May 8", model=model)
    assert verdict == {"verdict": "problem", "reason": "Wrong date."}
    assert "When?" in sent["prompt"] and "On May 9." in sent["prompt"] and "Result: May 8" in sent["prompt"]
    assert sent["system"] == checker.CHECKER_INSTRUCTIONS
    assert sent["tools"] is None  # the checker has no tools


def test_a_checker_that_crashes_does_not_block_the_answer():
    def broken(history, system=None, tools=None):
        raise RuntimeError("no connection")
    assert checker.review("q", "a", "e", model=broken) == OK


# --- how the loop uses the verdict ---

def test_without_a_checker_nothing_changes():
    assert answer([], "Hi", maker(text_reply("Hello"))) == "Hello"


def test_ok_verdict_returns_the_first_answer():
    check = fake_check(OK)
    assert answer([], "When?", maker(text_reply("On May 8.")), check=check) == "On May 8."
    assert len(check.seen) == 1


def test_checker_sees_the_tool_results_of_this_turn():
    check = fake_check(OK)
    model = maker(tool_reply("read_note", {"path": "Projects/Half marathon.md"}), text_reply("On May 8."))
    answer([], "When is the race?", model, check=check)
    assert check.seen[0]["question"] == "When is the race?"
    assert "1:55" in check.seen[0]["evidence"]  # text from the note the maker read


def test_problem_gives_the_maker_one_retry():
    check = fake_check(PROBLEM, OK)
    history = []
    text = answer(history, "When?", maker(text_reply("On May 9."), text_reply("On May 8.")), check=check)
    assert text == "On May 8."
    assert check.seen[1]["answer"] == "On May 8."
    note = history[2]
    assert note["content"] == CHECKER_FOUND.format(reason=PROBLEM["reason"])
    assert note["content"].startswith(NOTE) and not is_question(note)


def test_the_warning_can_be_kept_apart_from_the_answer():
    check = fake_check(PROBLEM, PROBLEM)
    warnings = []
    text = answer([], "When?", maker(text_reply("On May 9."), text_reply("On May 10.")), check=check, warnings=warnings)
    assert text == "On May 10."  # nothing added, so nothing odd is read aloud
    assert warnings == [PROBLEM["reason"]]


def test_checker_sees_notes_read_earlier_in_the_conversation():
    """A follow-up question is often answered from a note that was read one question ago."""
    check = fake_check(OK, OK)
    history = []
    first = maker(tool_reply("read_note", {"path": "Projects/Half marathon.md"}), text_reply("On May 8."))
    answer(history, "When is the race?", first, check=check)
    answer(history, "And what is my goal time?", maker(text_reply("Under 1:55.")), check=check)
    assert "1:55" in check.seen[1]["evidence"]  # the note from the first question is still evidence


def test_too_much_evidence_drops_the_oldest_results():
    history = []
    for number in range(30):
        history.append({"type": "function_call", "call_id": f"c{number}", "name": "read_note", "arguments": f"{number}"})
        history.append({"type": "function_call_output", "call_id": f"c{number}", "output": f"result {number} " + "x" * 3000})
    evidence = checker.gather_evidence(history)
    assert len(evidence) < checker.MAX_EVIDENCE_LENGTH + 1000
    assert "result 29 " in evidence and "result 0 " not in evidence


def test_two_problems_returns_the_answer_with_a_warning():
    check = fake_check(PROBLEM, PROBLEM)
    text = answer([], "When?", maker(text_reply("On May 9."), text_reply("On May 10.")), check=check)
    assert text.startswith("On May 10.")
    assert "could not confirm" in text and PROBLEM["reason"] in text
    assert len(check.seen) == 2  # one retry, never more
