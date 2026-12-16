"""Chat with Jarvis in the terminal.

The agent loop:
  1. Add the question to the history and send the whole history to the model.
  2. If the model asks for a tool, run the Python function and add the result to the history.
     If the tool would change a note, show the change and wait for a yes first.
  3. Repeat until the model answers in text.

Two kinds of memory:
  - Short term: the history, a plain Python list that lives in this file. The server keeps
    nothing for us: every call sends the list again. It is gone when the chat ends, and only
    the newest MAX_TURNS questions are kept.
  - Long term: the facts in memory.md (see memory.py). They are put into the instructions
    on every call, so they are there in every session.

Run from the repo root:  python -m jarvis.chat
Needs in .env: AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_DEPLOYMENT
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from openai import OpenAI

from jarvis.memory import memory_as_text
from jarvis.tools import TOOL_SCHEMAS, TOOLS, WRITE_TOOLS, preview_change

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
DEPLOYMENT = os.getenv("AZURE_OPENAI_DEPLOYMENT")
INSTRUCTIONS = (Path(__file__).parent / "instructions.md").read_text(encoding="utf-8")
MAX_TOOL_ROUNDS = 5  # stop runaway loops
MAX_TURNS = 20  # how many questions, with their tool calls and answers, the history keeps

_client = None  # made on first use, so the tests can import this file without a .env


def instructions():
    """The fixed instructions, plus the two things that change: the long-term memory and the clock."""
    now = datetime.now(ZoneInfo("Europe/Oslo"))
    return (
        f"{INSTRUCTIONS}\n{memory_as_text()}\n\n"
        f"Current date and time in Oslo: {now:%A %Y-%m-%d %H:%M}."
    )


def is_question(item):
    """True for the items in the history that are something the user typed."""
    return isinstance(item, dict) and item.get("role") == "user"


def trim(history):
    """Keep only the newest MAX_TURNS turns. A turn is one question and everything that followed it.

    We always cut right before a question, so a tool call is never separated from its result.
    """
    starts = [index for index, item in enumerate(history) if is_question(item)]
    if len(starts) > MAX_TURNS:
        del history[: starts[-MAX_TURNS]]


def call_model(history):
    """Send the history to the model and return its reply in our own format.

    This is the only function that knows which provider we use. To swap provider,
    rewrite this function and keep the return value the same:

      text        the model's answer as text ("" if it only asked for tools)
      tool_calls  a list of {"call_id", "name", "arguments"}, one per tool it wants run
      items       what to add to the history so the model remembers this reply
    """
    global _client
    if _client is None:
        _client = OpenAI(base_url=f"{ENDPOINT}/openai/v1/", api_key=API_KEY)
    response = _client.responses.create(
        model=DEPLOYMENT, instructions=instructions(), tools=TOOL_SCHEMAS, input=history,
    )
    tool_calls = [
        {"call_id": item.call_id, "name": item.name, "arguments": item.arguments}
        for item in response.output if item.type == "function_call"
    ]
    return {"text": response.output_text, "tool_calls": tool_calls, "items": list(response.output)}


def ask_user(preview):
    """Show a proposed change in the terminal and return True only if the user types y or yes."""
    print("\n  Jarvis wants to make this change:\n")
    for line in preview.splitlines():
        print(f"    {line}")
    return input("\n  Apply it? [y/N] ").strip().lower() in {"y", "yes"}


def run_tool(call, approve=ask_user):
    """Run one tool call from the model and return the result as a JSON string.

    A write tool only runs after approve(preview) returns True. A no goes back to the
    model as the tool result, so it knows the change was not made.
    """
    name = call["name"]
    func = TOOLS.get(name)
    try:
        args = json.loads(call["arguments"] or "{}")
        shown = ", ".join(f"{k}={v!r}" if len(str(v)) <= 60 else f"{k}=..." for k, v in args.items())
        print(f"  [tool] {name}({shown})")
        if func is None:
            raise LookupError(f"Unknown tool {name}")
        if name in WRITE_TOOLS and not approve(preview_change(name, args)):
            print("  [tool] declined by the user")
            return json.dumps({"declined": "The user said no to this change. Nothing was written."})
        result = func(**args)
    except Exception as exc:  # the model should hear about failures, not crash the chat
        result = {"error": f"{type(exc).__name__}: {exc}"}
        print(f"  [tool] error: {result['error']}")
    return json.dumps(result, ensure_ascii=False)


def answer(history, question, model=None, approve=ask_user):
    """One user turn: may involve several tool rounds. Adds everything to history."""
    model = model or call_model
    history.append({"role": "user", "content": question})
    trim(history)
    for _ in range(MAX_TOOL_ROUNDS):
        reply = model(history)
        history.extend(reply["items"])
        if not reply["tool_calls"]:
            return reply["text"]
        for call in reply["tool_calls"]:
            history.append(
                {"type": "function_call_output", "call_id": call["call_id"], "output": run_tool(call, approve)}
            )
    # Out of rounds. Say so in the history too, so the next question starts from a clean state.
    text = f"I stopped after {MAX_TOOL_ROUNDS} tool rounds without reaching an answer."
    history.append({"role": "assistant", "content": text})
    return text


def main():
    missing = [n for n, v in [("AZURE_OPENAI_ENDPOINT", ENDPOINT), ("AZURE_OPENAI_API_KEY", API_KEY),
                              ("AZURE_OPENAI_DEPLOYMENT", DEPLOYMENT)] if not v]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")

    print("Jarvis. Ask about the notes in the demo vault, or ask for a change. Type 'exit' to quit.\n")
    history = []  # the whole conversation: questions, tool calls, tool results, answers
    while True:
        try:
            question = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in {"exit", "quit", "q"}:
            break
        if not question:
            continue
        print(f"\nJarvis: {answer(history, question)}\n")


if __name__ == "__main__":
    main()
