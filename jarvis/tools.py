"""Tools the agent can call.

Milestone 1 has three read-only tools: read_note, list_notes, search_notes.
TOOL_SCHEMAS describes them to the model, TOOLS maps each name to its function.
"""

from pathlib import Path

# The vault the agent works on. Always the demo vault in this repo.
VAULT = Path(__file__).resolve().parent.parent / "demo_vault"

MAX_MATCHES = 50  # keeps a search result small enough to send to the model


def _inside_vault(path: str) -> Path:
    """Turn a vault-relative path into a real one, or raise ValueError if it leaves the vault."""
    # resolve() follows ".." and symlinks, and an absolute path replaces VAULT in the join.
    full = (VAULT / path).resolve()
    if not full.is_relative_to(VAULT):
        raise ValueError(f"Path is outside the vault: {path!r}")
    return full


def read_note(path: str) -> str:
    """Return the text of one note.

    path is relative to the vault root, for example "Projects/Half marathon.md".

    Rules (see the tests):
    - A note that exists comes back as its full text.
    - A note that does not exist raises FileNotFoundError.
    - A path that points outside the vault raises ValueError.
    """
    full = _inside_vault(path)
    if not full.is_file():
        raise FileNotFoundError(f"No such note: {path!r}")
    return full.read_text(encoding="utf-8")


def list_notes(folder: str = "") -> list[str]:
    """Return the paths of all notes in the vault, or in one folder of it, sorted."""
    root = _inside_vault(folder)
    if not root.is_dir():
        raise FileNotFoundError(f"No such folder: {folder!r}")
    return sorted(p.relative_to(VAULT).as_posix() for p in root.rglob("*.md"))


def search_notes(query: str) -> list[dict]:
    """Return the lines that contain query (case does not matter), with note path and line number."""
    needle = query.strip().lower()
    if not needle:
        raise ValueError("The search text is empty")
    matches = []
    for path in list_notes():
        for number, line in enumerate(read_note(path).splitlines(), start=1):
            if needle in line.lower():
                matches.append({"path": path, "line": number, "text": line.strip()})
                if len(matches) == MAX_MATCHES:
                    return matches
    return matches


TOOL_SCHEMAS = [
    {
        "type": "function",
        "name": "read_note",
        "description": "Read the full text of one note in the vault.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": 'Path relative to the vault root, for example "Projects/Half marathon.md"',
                }
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "list_notes",
        "description": (
            "List the paths of the notes in the vault. Use it to see which notes exist "
            "before reading one."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "folder": {
                    "type": "string",
                    "description": 'Only list this folder, for example "People". Leave out to list every note.',
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "search_notes",
        "description": (
            "Find the lines in all notes that contain a word or phrase (exact text, case does "
            f"not matter). Returns note path, line number and the line, at most {MAX_MATCHES} matches. "
            "Read the note afterwards to get the context."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The word or phrase to look for"}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]

TOOLS = {"read_note": read_note, "list_notes": list_notes, "search_notes": search_notes}
