"""Automated evaluation: run a set of questions with known answers and score the agent.

Each case in evals/cases.json has a question and what a good run must look like:

  must_include           text the answer must contain
  must_not_include       text the answer must not contain
  must_call              tools the agent must have called
  must_not_call          tools the agent must not have called
  approve                what the user answers if the agent proposes a note change (default: no)
  note_must_include      {"path", "text"}: text that must be in a note afterwards
  note_must_not_include  {"path", "text"}: text that must not be in a note afterwards
  memory_must_include    text that must be in the long-term memory afterwards

In the four list fields, an entry is either one text or a list of alternatives where one
is enough: ["May 8", "8 May"] passes on either. Text is compared without regard to case.

Every case starts fresh: an empty history, an empty memory and its own copy of the demo vault.
So nothing here changes the real demo vault or the real memory.md. The evaluation always uses
the demo vault, also when .env points the chat at another vault.

Run from the repo root:  python -m steward.evaluate
Run some cases only:     python -m steward.evaluate race-date roof-split
Run without the checker: python -m steward.evaluate --no-checker

The checker (see checker.py) is on by default, because that is how the chat runs. Turning it
off shows what the maker does alone, so the two runs can be compared.
The results are printed and written to evals/results.md.
"""
import contextlib
import io
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from steward import chat, checker, memory, tools

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "evals" / "cases.json"
RESULTS_FILE = ROOT / "evals" / "results.md"


def load_cases():
    return json.loads(CASES_FILE.read_text(encoding="utf-8"))


@contextlib.contextmanager
def sandbox():
    """Point the tools at a throwaway copy of the vault and an empty memory, then put things back."""
    real_vault, real_memory = tools.VAULT, memory.MEMORY_FILE
    with tempfile.TemporaryDirectory() as folder:
        # resolve() because the tools compare real paths, and the temp folder can be a link on macOS
        tools.VAULT = Path(folder).resolve() / "vault"
        shutil.copytree(tools.DEMO_VAULT, tools.VAULT)
        memory.MEMORY_FILE = Path(folder) / "memory.md"
        try:
            yield
        finally:
            tools.VAULT, memory.MEMORY_FILE = real_vault, real_memory


def tools_called(history):
    """The names of the tools the model asked for, in order."""
    names = []
    for item in history:
        # our own items are dicts, the ones from the OpenAI library are objects
        kind = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        if kind == "function_call":
            names.append(item["name"] if isinstance(item, dict) else item.name)
    return names


def _alternatives(entry):
    return [entry] if isinstance(entry, str) else list(entry)


def _in_text(entry, text):
    return any(alternative.lower() in text.lower() for alternative in _alternatives(entry))


def _in_list(entry, names):
    return any(alternative in names for alternative in _alternatives(entry))


def _show(entry):
    return " or ".join(repr(alternative) for alternative in _alternatives(entry))


def score(case, answer, called):
    """Compare one run with what the case expects. Returns the list of problems. Empty means passed.

    Must run inside the sandbox of that case, because it reads the notes and the memory.
    """
    problems = []
    for entry in case.get("must_include", []):
        if not _in_text(entry, answer):
            problems.append(f"answer lacks {_show(entry)}")
    for entry in case.get("must_not_include", []):
        if _in_text(entry, answer):
            problems.append(f"answer contains {_show(entry)}")
    for entry in case.get("must_call", []):
        if not _in_list(entry, called):
            problems.append(f"did not call {_show(entry)}")
    for entry in case.get("must_not_call", []):
        if _in_list(entry, called):
            problems.append(f"called {_show(entry)}")

    for key, wanted in (("note_must_include", True), ("note_must_not_include", False)):
        if key in case:
            path, text = case[key]["path"], case[key]["text"]
            found = text.lower() in tools.read_note(path).lower()
            if found != wanted:
                problems.append(f"{path} {'lacks' if wanted else 'contains'} {text!r}")

    if "memory_must_include" in case:
        text = case["memory_must_include"]
        if text.lower() not in "\n".join(memory.load_memory()).lower():
            problems.append(f"memory lacks {text!r}")
    return problems


def run_case(case, model=None, check=None):
    """Run one case from a fresh start. Returns a dict with the answer, the tools called and the problems.

    check is the checker to use, or None to run the maker alone.
    """
    history = []
    decision = bool(case.get("approve", False))
    flags = []  # the reasons the checker gave, each time it found a problem

    def recording_check(question, answer, evidence):
        verdict = check(question, answer, evidence)
        if verdict["verdict"] == "problem":
            flags.append(verdict["reason"])
        return verdict
    with sandbox():
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # hide the [tool] lines
                answer = chat.answer(history, case["question"], model=model, approve=lambda preview: decision,
                                     check=recording_check if check else None)
            called = tools_called(history)
            problems = score(case, answer, called)
        except Exception as exc:  # one broken case should not stop the whole run
            answer, called = "", tools_called(history)
            problems = [f"crashed with {type(exc).__name__}: {exc}"]
    return {"id": case["id"], "question": case["question"], "answer": answer,
            "called": called, "problems": problems, "passed": not problems,
            "checked": check is not None, "flags": flags}


def _cell(text):
    """Make a text safe for one cell of a Markdown table."""
    return " ".join(str(text).split()).replace("|", "\\|")


def _checker_cell(result):
    if not result["checked"]:
        return "off"
    if not result["flags"]:
        return "ok"
    return f"sent back {len(result['flags'])}x: " + " / ".join(result["flags"])


def report(results):
    """The results as a Markdown file: a summary line and one table row per case."""
    passed = sum(result["passed"] for result in results)
    checked = any(result["checked"] for result in results)
    sent_back = sum(bool(result["flags"]) for result in results)
    lines = [
        "# Evaluation results",
        "",
        f"Run on {datetime.now():%Y-%m-%d %H:%M}. Passed {passed} of {len(results)}.",
        f"Checker: on. It sent {sent_back} of {len(results)} answers back to the maker." if checked else "Checker: off.",
        "",
        "| Case | Question | Tools called | Answer | Checker | Result |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for result in results:
        verdict = "PASS" if result["passed"] else "FAIL: " + "; ".join(result["problems"])
        lines.append("| " + " | ".join(_cell(part) for part in (
            result["id"], result["question"], ", ".join(result["called"]) or "(none)",
            result["answer"], _checker_cell(result), verdict)) + " |")
    return "\n".join(lines) + "\n"


def main():
    cases = load_cases()
    arguments = sys.argv[1:]
    check = None if "--no-checker" in arguments else checker.review
    wanted = {argument for argument in arguments if not argument.startswith("--")}
    if wanted:
        unknown = wanted - {case["id"] for case in cases}
        if unknown:
            sys.exit(f"No such case: {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case["id"] in wanted]

    results = []
    for case in cases:
        result = run_case(case, check=check)
        results.append(result)
        print(f"{'PASS' if result['passed'] else 'FAIL'}  {result['id']}")
        for reason in result["flags"]:
            print(f"        checker sent it back: {reason}")
        for problem in result["problems"]:
            print(f"        {problem}")
        if not result["passed"]:  # show the run, so a failure can be understood from the terminal
            print(f"        tools called: {', '.join(result['called']) or '(none)'}")
            print(f"        answer: {' '.join(result['answer'].split())}")

    passed = sum(result["passed"] for result in results)
    print(f"\nPassed {passed} of {len(results)}.")
    if not wanted:  # a partial run should not replace the full results
        RESULTS_FILE.write_text(report(results), encoding="utf-8")
        print(f"Details in {RESULTS_FILE.relative_to(ROOT)}")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
