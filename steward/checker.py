"""The checker: a second agent that reviews the first agent's answer before the user sees it.

This is the maker-checker pattern. The maker (the loop in chat.py) does the work. The checker
is a separate model call with its own instructions and no tools. It sees only the question,
the evidence and the answer, and it returns a verdict:

    {"verdict": "ok", "reason": ""}
    {"verdict": "problem", "reason": "what is wrong"}

chat.py decides what to do with the verdict: on a problem the maker gets one retry.
"""
import json
from pathlib import Path

from steward.memory import memory_as_text

CHECKER_INSTRUCTIONS = (Path(__file__).parent / "checker_instructions.md").read_text(encoding="utf-8")
MAX_RESULT_LENGTH = 4000  # per tool result, so one long note cannot fill the checker's input
MAX_EVIDENCE_LENGTH = 40000  # in total. When a long conversation has more, the oldest results go first.


def _field(item, name):
    """Read one field from a history item. Our own items are dicts, the OpenAI library's are objects."""
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def gather_evidence(history):
    """Turn the history into text for the checker: each tool call with its result.

    The whole conversation counts, not only the last question. The maker still has the notes
    it read earlier, so the checker must see them too, or it would call a correct follow-up
    answer made up.
    """
    results = {_field(item, "call_id"): _field(item, "output")
               for item in history if _field(item, "type") == "function_call_output"}
    lines = []
    for item in history:
        if _field(item, "type") == "function_call":
            result = str(results.get(_field(item, "call_id"), "(no result)"))
            if len(result) > MAX_RESULT_LENGTH:
                result = result[:MAX_RESULT_LENGTH] + " ...(cut)"
            lines.append(f"Tool call: {_field(item, 'name')}({_field(item, 'arguments')})\nResult: {result}")
    while len(lines) > 1 and sum(len(line) for line in lines) > MAX_EVIDENCE_LENGTH:
        lines.pop(0)  # too much: drop the oldest tool result
    calls = "\n\n".join(lines) or "The maker called no tools."
    return f"{calls}\n\nThe maker's long-term memory:\n{memory_as_text()}"


def parse_verdict(text):
    """Read the checker's reply. A reply we cannot read counts as ok: the checker must never block the chat."""
    try:
        verdict = json.loads(text[text.index("{"): text.rindex("}") + 1])
        if verdict.get("verdict") == "problem" and str(verdict.get("reason", "")).strip():
            return {"verdict": "problem", "reason": str(verdict["reason"]).strip()}
    except (ValueError, AttributeError):
        pass
    return {"verdict": "ok", "reason": ""}


def review(question, answer, evidence, model=None):
    """Ask the checker model for a verdict on one answer."""
    if model is None:
        from steward.chat import call_model  # imported here because chat.py is the one that starts us
        model = call_model
    prompt = f"QUESTION:\n{question}\n\nEVIDENCE:\n{evidence}\n\nTHE MAKER'S ANSWER:\n{answer}"
    try:
        reply = model([{"role": "user", "content": prompt}], system=CHECKER_INSTRUCTIONS, tools=None)
    except Exception as exc:  # a broken checker should not take the maker's answer away from the user
        print(f"  [checker] could not run: {type(exc).__name__}: {exc}")
        return {"verdict": "ok", "reason": ""}
    return parse_verdict(reply["text"])
