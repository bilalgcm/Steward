"""Chat with Steward in the terminal.

The agent loop:
  1. Add the question to the history and send the whole history to the model.
  2. If the model asks for a tool, run the Python function and add the result to the history.
     If the tool would change a note, show the change and wait for a yes first.
  3. Repeat until the model answers in text.
  4. A second agent, the checker, reviews the answer (see checker.py). If it finds a problem,
     the first agent gets one retry.

Two kinds of memory:
  - Short term: the history, a plain Python list that lives in this file. The server keeps
    nothing for us: every call sends the list again. It is gone when the chat ends, and only
    the newest MAX_TURNS questions are kept.
  - Long term: the facts in memory.md (see memory.py). They are put into the instructions
    on every call, so they are there in every session.

Run from the repo root:  python -m steward.chat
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

from steward import checker, tools
from steward.memory import memory_as_text
from steward.tools import TOOL_SCHEMAS, TOOLS, WRITE_TOOLS, preview_change

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
DEPLOYMENT = os.getenv("AZURE_OPENAI_DEPLOYMENT")
# How long the model thinks before it answers: minimal, low, medium or high. Higher is slower.
# Low keeps a spoken conversation quick; medium was the model's default before.
REASONING = os.getenv("STEWARD_REASONING", "low").strip() or None
INSTRUCTIONS = (Path(__file__).parent / "instructions.md").read_text(encoding="utf-8")
MAX_TOOL_ROUNDS = 5  # stop runaway loops
# Messages our own code puts into the history all start with NOTE, so we can tell them
# apart from what the user typed. They use the "user" role because that is what the API accepts.
NOTE = "Note from the system, not from the user: "
OUT_OF_ROUNDS = NOTE + (
    "You have used all your tool rounds for this question. Do not call any more tools. "
    "Answer now with what you have found, or say that the notes do not hold the answer."
)
CHECKER_FOUND = NOTE + (
    "A checker reviewed your last answer and found this problem: {reason} "
    "Write your whole answer to the user's question again, fixed, as if it were your first answer. "
    "Use tools if you need to look again. Do not mention the checker, and do not call it a correction."
)
MAX_VAULT_RULES = 4000  # characters of the vault's own CLAUDE.md that go into the instructions
MAX_TURNS = 20  # how many questions, with their tool calls and answers, the history keeps

EXTRA_INSTRUCTIONS = ""  # server.py sets this when the user talks instead of types

_client = None  # made on first use, so the tests can import this file without a .env


def vault_rules():
    """A vault can carry its own rules in a CLAUDE.md file in its root. If it does, the agent gets them."""
    rules = tools.VAULT / "CLAUDE.md"
    if not rules.is_file():
        return ""
    return (
        "\nThe owner of this vault wrote these rules for assistants that work in it. Follow them, "
        "except where they conflict with the rules above. Your name is still Steward.\n"
        "--- start of the vault's rules ---\n"
        f"{rules.read_text(encoding='utf-8')[:MAX_VAULT_RULES]}\n"
        "--- end of the vault's rules ---\n"
    )


def instructions():
    """The fixed instructions, plus what can change: the vault's rules, the long-term memory and the clock."""
    now = datetime.now(ZoneInfo("Europe/Oslo"))
    return (
        f"{INSTRUCTIONS}\n{vault_rules()}{EXTRA_INSTRUCTIONS}\n\n{memory_as_text()}\n\n"
        f"Current date and time in Oslo: {now:%A %Y-%m-%d %H:%M}."
    )


def is_question(item):
    """True for the items in the history that are something the user typed."""
    if not isinstance(item, dict) or item.get("role") != "user":
        return False
    return not item["content"].startswith(NOTE)


def trim(history):
    """Keep only the newest MAX_TURNS turns. A turn is one question and everything that followed it.

    We always cut right before a question, so a tool call is never separated from its result.
    """
    starts = [index for index, item in enumerate(history) if is_question(item)]
    if len(starts) > MAX_TURNS:
        del history[: starts[-MAX_TURNS]]


def call_model(history, system=None, tools=TOOL_SCHEMAS):
    """Send the history to the model and return its reply in our own format.

    system and tools are only given by the checker, which has its own instructions and no tools.

    This is the only function that knows which provider we use. To swap provider,
    rewrite this function and keep the return value the same:

      text        the model's answer as text ("" if it only asked for tools)
      tool_calls  a list of {"call_id", "name", "arguments"}, one per tool it wants run
      items       what to add to the history so the model remembers this reply
    """
    global _client
    if _client is None:
        _client = OpenAI(base_url=f"{ENDPOINT}/openai/v1/", api_key=API_KEY)
    extra = {"tools": tools} if tools else {}
    if REASONING:
        extra["reasoning"] = {"effort": REASONING}
    response = _client.responses.create(
        model=DEPLOYMENT, instructions=system or instructions(), input=history, **extra,
    )
    tool_calls = [
        {"call_id": item.call_id, "name": item.name, "arguments": item.arguments}
        for item in response.output if item.type == "function_call"
    ]
    return {"text": response.output_text, "tool_calls": tool_calls, "items": list(response.output)}


def ask_user(preview):
    """Show a proposed change in the terminal and return True only if the user types y or yes."""
    print("\n  Steward wants to make this change:\n")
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


def work(history, model, approve):
    """The maker: call the model and run tools until it answers in text. Returns the answer."""
    for _ in range(MAX_TOOL_ROUNDS):
        reply = model(history)
        history.extend(reply["items"])
        if not reply["tool_calls"]:
            return reply["text"]
        for call in reply["tool_calls"]:
            history.append(
                {"type": "function_call_output", "call_id": call["call_id"], "output": run_tool(call, approve)}
            )
    # Out of rounds. Give the model one last call to answer with what it has found so far.
    history.append({"role": "user", "content": OUT_OF_ROUNDS})
    reply = model(history)
    if not reply["tool_calls"]:
        history.extend(reply["items"])
        return reply["text"]
    # It asked for a tool again. Give up, and say so in the history too, so the next
    # question starts from a clean state.
    text = f"I stopped after {MAX_TOOL_ROUNDS} tool rounds without reaching an answer."
    history.append({"role": "assistant", "content": text})
    return text


def answer(history, question, model=None, approve=ask_user, check=None, warnings=None):
    """One user turn. The maker answers, and if check is given, the checker reviews the answer.

    check is a function (question, answer, evidence) -> {"verdict", "reason"}, normally
    checker.review. Without it the maker's first answer is returned as it is.

    If the checker still sees a problem after the retry, its reason is added to the end of
    the answer. Give a list as warnings to get the reason there instead, apart from the answer.
    The voice page does that, so the reason is shown on the page but not read aloud.
    """
    model = model or call_model
    history.append({"role": "user", "content": question})
    trim(history)
    text = work(history, model, approve)
    if check is None:
        return text

    # The checker gets the tool results of the whole conversation, not only of this question,
    # because the maker may answer a follow-up from a note it read earlier.
    verdict = check(question, text, checker.gather_evidence(history))
    if verdict["verdict"] == "ok":
        print("  [checker] ok")
        return text

    # The checker found a problem. Tell the maker what, and let it try once more.
    print(f"  [checker] problem: {verdict['reason']}")
    history.append({"role": "user", "content": CHECKER_FOUND.format(reason=verdict["reason"])})
    text = work(history, model, approve)
    verdict = check(question, text, checker.gather_evidence(history))
    if verdict["verdict"] == "ok":
        print("  [checker] ok after one retry")
        return text
    print(f"  [checker] still a problem: {verdict['reason']}")
    if warnings is not None:
        warnings.append(verdict["reason"])
        return text
    return f"{text}\n\n(The checker could not confirm this answer: {verdict['reason']})"


def main():
    missing = [n for n, v in [("AZURE_OPENAI_ENDPOINT", ENDPOINT), ("AZURE_OPENAI_API_KEY", API_KEY),
                              ("AZURE_OPENAI_DEPLOYMENT", DEPLOYMENT)] if not v]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")

    if tools.vault_problem():
        sys.exit(tools.vault_problem())
    print("Steward. Ask about the notes, or ask for a change. Type 'exit' to quit.")
    print(tools.describe_vault() + "\n")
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
        print(f"\nSteward: {answer(history, question, check=checker.review)}\n")


if __name__ == "__main__":
    main()
