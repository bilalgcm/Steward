"""Steward with a voice: a small local web page where you talk and Steward answers aloud.

What runs where:
  - This file is a small web server on your own machine. It runs the same agent loop as
    the terminal chat (chat.answer), with the same tools, memory and checker.
  - The page (web/index.html) runs in the browser. It records your voice, turns it into
    text with the NB-Whisper model, sends the text here, and reads the answer aloud.
    The speech model runs in the browser, so no audio ever leaves the machine.

The page and the server talk with two calls:
  POST /ask      {"question": "..."}   a new question
  POST /approve  {"yes": true}         the answer to "Apply this change?"
  POST /speak    {"text": "...", "language": "no"}   returns MP3 audio (see speech.py)
  POST /quit     {}                    turns the server off (the "Turn off Steward" button)
  POST /graph    {}                    the notes and their links, drawn behind the page
The first two return one of:
  {"type": "answer",   "text": "..."}     Steward is done. May also carry "warning": what the
                                          checker could not confirm. Shown, never read aloud.
                                          "notes" lists the notes it read or changed for this
                                          answer, so the page can light them up in the graph.
  {"type": "approval", "preview": "..."}  Steward wants to change a note and waits for a yes
  {"type": "error",    "text": "..."}

Run from the repo root:  python -m steward.server
Then the page opens at http://127.0.0.1:8765. Use Chrome. Add --no-checker for faster answers.
Add --no-browser to start without opening a tab (the Steward app in mac/ opens its own window).
"""
import json
import queue
import secrets
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from steward import chat, checker, speech, tools

HOST, PORT = "127.0.0.1", 8765  # 127.0.0.1 means only this machine can reach the server
WEB = Path(__file__).parent / "web"
PAGE = WEB / "index.html"
SCRIPTS = {"/vad.js", "/graph.js"}  # the only other files the page may load from us
APPROVAL_TIMEOUT = 300  # seconds to wait for a yes or no before the change counts as declined

VOICE_INSTRUCTIONS = (
    "The user talks to you by voice and your answer is read aloud. Answer in one to three short "
    "sentences, or up to five when you give advice. No lists, no Markdown, no file paths and no note "
    "links: say the name of a note instead. Do not use dashes. "
    "The question comes from speech recognition, so a name can be misspelled. Search for the closest match. "
    "The user may greet you or call you by another name, such as the name of your voice. They mean you: "
    "answer like a person would, without searching the notes for that name."
)


class Session:
    """One conversation. Runs the agent in its own thread, so it can stop and wait for an approval."""

    def __init__(self, model=None, check=None):
        self.model, self.check = model, check
        self.history = []
        self.events = queue.Queue()     # from the agent to the page: an answer or an approval request
        self.decisions = queue.Queue()  # from the page to the agent: yes or no
        self.busy = threading.Lock()
        self.waiting = False            # True while the agent waits for a yes or no

    def ask(self, question):
        """Start on a question. Returns the first thing the page has to show."""
        question = str(question).strip()
        if not question:
            return {"type": "error", "text": "The question is empty."}
        if not self.busy.acquire(blocking=False):
            return {"type": "error", "text": "Still working on the last question."}
        while not self.events.empty():  # leftovers from a question that timed out
            self.events.get_nowait()
        threading.Thread(target=self._work, args=(question,), daemon=True).start()
        return self.events.get()

    def decide(self, yes):
        """Pass the user's yes or no on to the waiting agent. Returns what the page has to show next."""
        if not self.waiting:
            return {"type": "error", "text": "There is no change waiting for an answer."}
        self.waiting = False
        self.decisions.put(bool(yes))
        return self.events.get()

    def _work(self, question):
        started = time.monotonic()
        try:
            warnings = []
            text = chat.answer(self.history, question, model=self.model, approve=self._approve,
                               check=self.check, warnings=warnings)
            result = {"type": "answer", "text": text, "notes": notes_used(self.history, question)}
            if warnings:
                result["warning"] = warnings[0]
        except Exception as exc:
            result = {"type": "error", "text": f"{type(exc).__name__}: {exc}"}
        print(f"  [time] Steward answered in {time.monotonic() - started:.1f} s")
        self.busy.release()
        self.events.put(result)

    def _approve(self, preview):
        """Called by the agent loop before a write. Hands the preview to the page and waits."""
        self.waiting = True
        self.events.put({"type": "approval", "preview": preview})
        try:
            return self.decisions.get(timeout=APPROVAL_TIMEOUT)
        except queue.Empty:
            self.waiting = False
            return False  # nobody answered: the safe choice is no


NOTE_TOOLS = {"read_note", "create_note", "append_to_note", "replace_in_note"}


def _field(item, key):
    """History items are dicts or objects from the OpenAI library. Read a field from either."""
    return item.get(key) if isinstance(item, dict) else getattr(item, key, None)


def notes_used(history, question):
    """The notes Steward read or changed since the question was asked, in order, each once."""
    notes = []
    for item in reversed(history):
        if _field(item, "role") == "user" and _field(item, "content") == question:
            break
        if _field(item, "type") == "function_call" and _field(item, "name") in NOTE_TOOLS:
            try:
                path = json.loads(_field(item, "arguments") or "{}").get("path")
            except ValueError:
                continue
            if isinstance(path, str) and path not in notes:
                notes.append(path)
    return notes[::-1]


def make_handler(session, token):
    """Build the request handler. token is a secret only our own page knows, so no other
    website open in the browser can send questions or approve changes."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, content_type="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            charset = "" if content_type.startswith("audio/") else "; charset=utf-8"
            self.send_header("Content-Type", content_type + charset)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path in SCRIPTS:
                return self._send(200, (WEB / self.path[1:]).read_bytes(), "text/javascript")
            if self.path != "/":
                return self._send(404, {"type": "error", "text": "Not found."})
            page = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", token)
            page = page.replace("__NEURAL_VOICE__", "yes" if speech.is_configured() else "no")
            self._send(200, page.encode("utf-8"), "text/html")

        def do_POST(self):
            if self.headers.get("X-Steward-Token") != token:
                return self._send(403, {"type": "error", "text": "Wrong or missing token. Reload the page."})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except ValueError:
                return self._send(400, {"type": "error", "text": "The request is not valid JSON."})
            if self.path == "/ask":
                if isinstance(body.get("speech_ms"), (int, float)):
                    print(f"  [time] speech to text took {body['speech_ms'] / 1000:.1f} s ({str(body.get('speech_setup', ''))[:80]})")
                return self._send(200, session.ask(body.get("question", "")))
            if self.path == "/approve":
                return self._send(200, session.decide(body.get("yes", False)))
            if self.path == "/speak":
                try:
                    started = time.monotonic()
                    audio = speech.speak(str(body.get("text", "")), str(body.get("language", "no")))
                    print(f"  [time] the voice took {time.monotonic() - started:.1f} s")
                except Exception as exc:
                    print(f"  [speech] failed: {type(exc).__name__}: {exc}")
                    return self._send(502, {"type": "error", "text": "The voice is not available right now."})
                return self._send(200, audio, "audio/mpeg")
            if self.path == "/graph":
                try:
                    return self._send(200, tools.link_graph())
                except Exception as exc:
                    print(f"  [graph] failed: {type(exc).__name__}: {exc}")
                    return self._send(200, {"nodes": [], "links": []})
            if self.path == "/quit":
                self._send(200, {"type": "bye"})
                # shutdown() waits for the server loop to stop, so it has to run in its own thread
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._send(404, {"type": "error", "text": "Not found."})

        def log_message(self, *args):  # keep the terminal for the [tool] and [checker] lines
            pass

    return Handler


def main():
    missing = [n for n, v in [("AZURE_OPENAI_ENDPOINT", chat.ENDPOINT), ("AZURE_OPENAI_API_KEY", chat.API_KEY),
                              ("AZURE_OPENAI_DEPLOYMENT", chat.DEPLOYMENT)] if not v]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")

    if tools.vault_problem():
        sys.exit(tools.vault_problem())

    chat.EXTRA_INSTRUCTIONS = VOICE_INSTRUCTIONS
    check = None if "--no-checker" in sys.argv else checker.review
    server = ThreadingHTTPServer((HOST, PORT), make_handler(Session(check=check), secrets.token_urlsafe(16)))
    url = f"http://{HOST}:{PORT}"
    print(f"Steward is listening at {url}  (Ctrl+C to stop)")
    print(tools.describe_vault())
    print("Spoken answers: " + ("Azure neural voice" if speech.is_configured()
                                else "off (no AZURE_SPEECH_KEY and AZURE_SPEECH_REGION in .env)"))
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
        print("Turned off from the page.")
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
