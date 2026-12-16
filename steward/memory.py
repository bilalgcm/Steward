"""Long-term memory: what Steward remembers from one session to the next.

The memory is one small text file, memory.md in the repo root, with one fact per line.
chat.py puts the whole file into the instructions on every call, so the model always
"knows" it. The model adds and removes facts with the remember and forget tools.

The vault holds the user's notes. The memory holds what Steward has learned about the user
and about how they want Steward to work. memory.md is ignored by git: it is personal.
"""

from datetime import date
from pathlib import Path

MEMORY_FILE = Path(__file__).resolve().parent.parent / "memory.md"
MAX_FACTS = 50  # the whole file goes into every call, so it has to stay small
MAX_FACT_LENGTH = 200


def load_memory() -> list[str]:
    """Return the remembered facts, oldest first. Each one looks like "2026-12-16: likes short answers"."""
    if not MEMORY_FILE.is_file():
        return []
    lines = MEMORY_FILE.read_text(encoding="utf-8").splitlines()
    return [line[2:] for line in lines if line.startswith("- ")]


def _save(facts: list[str]) -> None:
    MEMORY_FILE.write_text("".join(f"- {fact}\n" for fact in facts), encoding="utf-8")


def _text_of(fact: str) -> str:
    """The fact without its date in front."""
    return fact.split(": ", 1)[1]


def remember(fact: str) -> str:
    """Save one fact for later sessions."""
    fact = " ".join(fact.split())  # one line, single spaces
    if not fact:
        raise ValueError("The fact is empty")
    if len(fact) > MAX_FACT_LENGTH:
        raise ValueError(f"The fact is too long. Keep it under {MAX_FACT_LENGTH} characters.")
    facts = load_memory()
    if any(_text_of(old).lower() == fact.lower() for old in facts):
        return "Already remembered."
    if len(facts) >= MAX_FACTS:
        raise ValueError(f"The memory is full ({MAX_FACTS} facts). Forget one that is out of date first.")
    _save(facts + [f"{date.today().isoformat()}: {fact}"])
    return f"Remembered: {fact}"


def forget(fact: str) -> str:
    """Remove one fact. fact must be the text of a remembered fact, without the date."""
    wanted = " ".join(fact.split()).lower()
    facts = load_memory()
    kept = [old for old in facts if _text_of(old).lower() != wanted]
    if len(kept) == len(facts):
        raise LookupError(f"No remembered fact with exactly this text: {fact!r}")
    _save(kept)
    return f"Forgot: {fact}"


def memory_as_text() -> str:
    """The memory as a block of text for the instructions."""
    facts = load_memory()
    if not facts:
        return "You remember nothing from earlier sessions yet."
    return "What you remember from earlier sessions (date saved: fact):\n" + "\n".join(f"- {f}" for f in facts)
