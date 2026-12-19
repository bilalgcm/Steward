"""Tools the agent can call.

Read-only tools (milestone 1): read_note, list_notes, search_notes.
Write tools (milestone 2): create_note, append_to_note, replace_in_note.
Memory tools (milestone 3): remember, forget. The functions live in memory.py.

TOOL_SCHEMAS describes them to the model, TOOLS maps each name to its function.
WRITE_TOOLS names the ones that change the vault. The loop in chat.py asks the user
for a yes before it runs any of those. There is no tool that deletes a note.

Which vault: the demo vault in this repo, unless .env names another one:
  STEWARD_VAULT    the folder of the vault to work on, for example ~/Documents/MyVault
  STEWARD_HIDDEN   folder names the agent may never read or change, separated by commas.
                   Default: Private
The path of a real vault lives only in .env, which git ignores, so it never reaches the repo.
"""

import difflib
import os
import re
from pathlib import Path

from dotenv import load_dotenv

from steward.memory import forget, remember

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DEMO_VAULT = ROOT / "demo_vault"


def resolve_vault(setting):
    """Turn the STEWARD_VAULT setting into a folder. Empty means the demo vault."""
    setting = (setting or "").strip()
    return Path(os.path.expanduser(setting)).resolve() if setting else DEMO_VAULT


def parse_hidden(setting):
    """Turn the STEWARD_HIDDEN setting into a set of folder names, in lower case."""
    return {name.strip().lower() for name in setting.split(",") if name.strip()}


# The vault the agent works on, and the folders in it that are off limits.
VAULT = resolve_vault(os.getenv("STEWARD_VAULT"))
HIDDEN = parse_hidden(os.getenv("STEWARD_HIDDEN", "Private"))


def vault_problem():
    """A message if the vault setting cannot be used, else None. The chat checks this at start."""
    if not VAULT.is_dir():
        return f"STEWARD_VAULT in .env points to a folder that does not exist: {VAULT}"
    return None


def describe_vault():
    """One line for the terminal, so it is always clear which notes the agent is working on."""
    if VAULT == DEMO_VAULT:
        return "Vault: the demo vault"
    hidden = ", ".join(sorted(HIDDEN)) or "none"
    return f"Vault: {VAULT}  (your own notes. Off limits: {hidden})"


def is_hidden(relative: Path) -> bool:
    """True for a path the agent may not touch: a hidden folder such as Private, or anything
    whose name starts with a dot, such as .obsidian and .git."""
    return any(part.startswith(".") or part.lower() in HIDDEN for part in relative.parts)

MAX_MATCHES = 50  # keeps a search result small enough to send to the model


def _inside_vault(path: str) -> Path:
    """Turn a vault-relative path into a real one, or raise ValueError if it leaves the vault."""
    # resolve() follows ".." and symlinks, and an absolute path replaces VAULT in the join.
    full = (VAULT / path).resolve()
    if not full.is_relative_to(VAULT):
        raise ValueError(f"Path is outside the vault: {path!r}")
    if is_hidden(full.relative_to(VAULT)):
        raise PermissionError(f"This part of the vault is off limits to you: {path!r}")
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
    notes = (p.relative_to(VAULT) for p in root.rglob("*.md"))
    return sorted(note.as_posix() for note in notes if not is_hidden(note))


WIKILINK = re.compile(r"\[\[([^\]|#^]+)")  # [[Note]], [[Note|shown text]], [[Note#heading]]


def link_graph() -> dict:
    """The notes and the [[links]] between them, like Obsidian's graph view. For the voice page.

    Returns {"nodes": [{"id": path, "name": note name}], "links": [[path, path], ...]}.
    A link is matched the way Obsidian does it: by note name, or by path without .md.
    Hidden folders are left out, like everywhere else, and so are links to notes that do not exist.
    """
    paths = list_notes()
    by_name = {}
    for path in paths:
        by_name.setdefault(Path(path).stem.lower(), path)
        by_name[path[:-3].lower()] = path
    links = set()
    for path in paths:
        try:
            text = (VAULT / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for target in WIKILINK.findall(text):
            other = by_name.get(target.strip().lower().removesuffix(".md"))
            if other and other != path:
                links.add(tuple(sorted((path, other))))
    return {"nodes": [{"id": path, "name": Path(path).stem} for path in paths],
            "links": [list(link) for link in sorted(links)]}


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


def plan_change(name: str, args: dict) -> tuple[Path, str, str]:
    """Work out what a write tool would do, without doing it.

    Returns (file, text before, text after). Raises an error if the change is not allowed.
    Both the preview and the real write go through here, so what the user says yes to
    is exactly what gets written.
    """
    path = args["path"]
    full = _inside_vault(path)
    if full.suffix != ".md":
        raise ValueError(f"A note path must end in .md: {path!r}")

    if name == "create_note":
        if full.exists():
            raise FileExistsError(f"The note already exists: {path!r}")
        return full, "", args["content"].rstrip("\n") + "\n"

    if not full.is_file():
        raise FileNotFoundError(f"No such note: {path!r}")
    before = full.read_text(encoding="utf-8")

    if name == "append_to_note":
        gap = "" if before.endswith("\n") or not before else "\n"
        return full, before, before + gap + args["text"].rstrip("\n") + "\n"

    if name == "replace_in_note":
        count = before.count(args["old_text"])
        if count != 1:
            raise ValueError(f"old_text must be in the note exactly once, found it {count} times")
        return full, before, before.replace(args["old_text"], args["new_text"])

    raise LookupError(f"Not a write tool: {name}")


def preview_change(name: str, args: dict) -> str:
    """Return the change as a diff the user can read: lines with - go away, lines with + are new."""
    full, before, after = plan_change(name, args)
    label = full.relative_to(VAULT).as_posix()
    diff = difflib.unified_diff(
        before.splitlines(), after.splitlines(),
        fromfile="(new note)" if name == "create_note" else label, tofile=label, lineterm="",
    )
    return "\n".join(diff)


def _write(name: str, args: dict) -> str:
    full, _, after = plan_change(name, args)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(after, encoding="utf-8")
    return f"Done: {name} on {full.relative_to(VAULT).as_posix()}"


def create_note(path: str, content: str) -> str:
    """Create a new note. Fails if the note already exists."""
    return _write("create_note", {"path": path, "content": content})


def append_to_note(path: str, text: str) -> str:
    """Add text to the end of a note that exists."""
    return _write("append_to_note", {"path": path, "text": text})


def replace_in_note(path: str, old_text: str, new_text: str) -> str:
    """Swap one piece of text in a note for another. old_text must be in the note exactly once."""
    return _write("replace_in_note", {"path": path, "old_text": old_text, "new_text": new_text})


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
    {
        "type": "function",
        "name": "create_note",
        "description": (
            "Create a new note. Fails if the note already exists, so check first. "
            "The user is asked to approve before anything is written."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": 'Path relative to the vault root, ending in .md, for example "People/Kari Moen.md"',
                },
                "content": {"type": "string", "description": "The full text of the new note"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "append_to_note",
        "description": (
            "Add text to the end of a note that exists. "
            "The user is asked to approve before anything is written."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path of the note, relative to the vault root"},
                "text": {"type": "string", "description": "The text to add at the end"},
            },
            "required": ["path", "text"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "replace_in_note",
        "description": (
            "Change one piece of a note: old_text is swapped for new_text. old_text must match the "
            "note exactly and be in it only once, so read the note first and keep the piece small. "
            "The user is asked to approve before anything is written."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path of the note, relative to the vault root"},
                "old_text": {"type": "string", "description": "The exact text to replace"},
                "new_text": {"type": "string", "description": "The text to put in its place"},
            },
            "required": ["path", "old_text", "new_text"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "remember",
        "description": (
            "Save one short fact to your long-term memory, so you still know it in later sessions. "
            "Use it for things about the user and how they want you to work, not for things that "
            "belong in a note."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "fact": {"type": "string", "description": "One fact in one short sentence"}
            },
            "required": ["fact"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "forget",
        "description": "Remove one fact from your long-term memory, when it is wrong or out of date.",
        "parameters": {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "The exact text of the remembered fact, without the date in front",
                }
            },
            "required": ["fact"],
            "additionalProperties": False,
        },
    },
]

TOOLS = {
    "read_note": read_note,
    "list_notes": list_notes,
    "search_notes": search_notes,
    "create_note": create_note,
    "append_to_note": append_to_note,
    "replace_in_note": replace_in_note,
    "remember": remember,
    "forget": forget,
}

# The tools that change the vault. chat.py asks the user before it runs one of these.
WRITE_TOOLS = {"create_note", "append_to_note", "replace_in_note"}
