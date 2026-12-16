"""Tests for the agent loop. A fake model stands in for the real one, so no keys are needed."""

import json

from steward.chat import MAX_TOOL_ROUNDS, OUT_OF_ROUNDS, answer, is_question


def tool_reply(name, arguments, call_id="call_1"):
    """What call_model returns when the model asks for one tool."""
    call = {"call_id": call_id, "name": name, "arguments": json.dumps(arguments)}
    return {"text": "", "tool_calls": [call], "items": [{"type": "function_call", **call}]}


def text_reply(text):
    """What call_model returns when the model answers in text."""
    return {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]}


class FakeModel:
    """Gives back the prepared replies in order and remembers how long the history was each time."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.history_lengths = []

    def __call__(self, history):
        self.history_lengths.append(len(history))
        return self.replies.pop(0)


def tool_outputs(history):
    return [item for item in history if isinstance(item, dict) and item.get("type") == "function_call_output"]


def test_answers_without_tools():
    history = []
    assert answer(history, "Hi", FakeModel([text_reply("Hello")])) == "Hello"
    assert history[0] == {"role": "user", "content": "Hi"}
    assert len(history) == 2


def test_runs_the_tool_and_sends_the_result_back():
    model = FakeModel([tool_reply("read_note", {"path": "Projects/Half marathon.md"}), text_reply("Under 1:55")])
    history = []
    assert answer(history, "What is the goal time?", model) == "Under 1:55"
    (output,) = tool_outputs(history)
    assert output["call_id"] == "call_1"
    assert "1:55" in json.loads(output["output"])
    # second call saw: question, tool call, tool result
    assert model.history_lengths == [1, 3]


def test_tool_error_goes_back_to_the_model():
    model = FakeModel([tool_reply("read_note", {"path": "../README.md"}), text_reply("Sorry")])
    history = []
    assert answer(history, "Read outside the vault", model) == "Sorry"
    assert "ValueError" in json.loads(tool_outputs(history)[0]["output"])["error"]


def test_unknown_tool_goes_back_to_the_model():
    model = FakeModel([tool_reply("delete_note", {}), text_reply("I cannot do that")])
    history = []
    answer(history, "Delete a note", model)
    assert "Unknown tool" in json.loads(tool_outputs(history)[0]["output"])["error"]


def test_history_carries_over_to_the_next_question():
    model = FakeModel([text_reply("One"), text_reply("Two")])
    history = []
    answer(history, "First", model)
    answer(history, "Second", model)
    assert model.history_lengths == [1, 3]


def test_stops_after_max_tool_rounds():
    model = FakeModel([tool_reply("list_notes", {}) for _ in range(MAX_TOOL_ROUNDS + 3)])
    history = []
    text = answer(history, "Loop forever", model)
    assert "stopped" in text
    assert len(model.history_lengths) == MAX_TOOL_ROUNDS + 1  # the rounds, plus one last chance
    assert history[-1] == {"role": "assistant", "content": text}


def test_out_of_rounds_gets_one_last_chance_to_answer():
    replies = [tool_reply("list_notes", {}) for _ in range(MAX_TOOL_ROUNDS)]
    model = FakeModel(replies + [text_reply("The notes do not say.")])
    history = []
    assert answer(history, "Something hard", model) == "The notes do not say."
    assert history[-2] == {"role": "user", "content": OUT_OF_ROUNDS}  # the nudge to answer now
    assert not is_question(history[-2])  # it does not count as a question from the user
    assert history[-1] == {"role": "assistant", "content": "The notes do not say."}
