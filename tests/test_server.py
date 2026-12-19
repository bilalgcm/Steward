"""Tests for the voice server: the Session that waits for approvals, and the HTTP layer. Fake models only."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from steward import server, tools

NOTE = "Inbox/Loose thoughts.md"


@pytest.fixture(autouse=True)
def vault_copy(tmp_path, monkeypatch):
    import shutil
    copy = tmp_path / "vault"
    shutil.copytree(tools.VAULT, copy)
    monkeypatch.setattr(tools, "VAULT", copy)


def says(*texts):
    texts = list(texts)

    def model(history):
        text = texts.pop(0)
        return {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]}
    return model


def writes_then_says(text):
    call = {"call_id": "c1", "name": "append_to_note", "arguments": json.dumps({"path": NOTE, "text": "- socks"})}
    replies = [
        {"text": "", "tool_calls": [call], "items": [{"type": "function_call", **call}]},
        {"text": text, "tool_calls": [], "items": [{"role": "assistant", "content": text}]},
    ]
    return lambda history: replies.pop(0)


# --- the session ---

def test_a_question_gets_an_answer():
    session = server.Session(model=says("Hello"))
    assert session.ask("Hi") == {"type": "answer", "text": "Hello", "notes": []}


def test_the_conversation_is_remembered_between_questions():
    session = server.Session(model=says("One", "Two"))
    session.ask("First")
    session.ask("Second")
    assert [item["content"] for item in session.history if item.get("role") == "user"] == ["First", "Second"]


def test_a_checker_doubt_comes_apart_from_the_answer():
    doubt = {"verdict": "problem", "reason": "Not in the notes."}
    session = server.Session(model=says("First try", "Second try"), check=lambda q, a, e: doubt)
    assert session.ask("Hi") == {"type": "answer", "text": "Second try", "notes": [], "warning": "Not in the notes."}


def test_empty_question_is_an_error():
    assert server.Session(model=says("x")).ask("   ")["type"] == "error"


def test_a_write_stops_and_waits_and_yes_applies_it():
    session = server.Session(model=writes_then_says("Added."))
    reply = session.ask("Add socks")
    assert reply["type"] == "approval" and "+- socks" in reply["preview"]
    assert "socks" not in tools.read_note(NOTE)  # nothing written while it waits
    assert session.decide(True) == {"type": "answer", "text": "Added.", "notes": [NOTE]}
    assert "socks" in tools.read_note(NOTE)


def test_no_leaves_the_note_alone():
    session = server.Session(model=writes_then_says("Left it."))
    session.ask("Add socks")
    assert session.decide(False) == {"type": "answer", "text": "Left it.", "notes": [NOTE]}
    assert "socks" not in tools.read_note(NOTE)


def test_no_answer_in_time_counts_as_no(monkeypatch):
    monkeypatch.setattr(server, "APPROVAL_TIMEOUT", 0.05)
    session = server.Session(model=writes_then_says("Left it."))
    assert session.ask("Add socks")["type"] == "approval"
    session.busy.acquire(timeout=2)  # wait until the agent has given up and finished
    session.busy.release()
    assert "socks" not in tools.read_note(NOTE)
    assert session.decide(True)["type"] == "error"  # too late, nothing is waiting any more


def test_approve_without_a_waiting_change_is_an_error():
    assert server.Session(model=says("x")).decide(True)["type"] == "error"


def test_a_second_question_while_waiting_is_refused():
    session = server.Session(model=writes_then_says("Done."))
    session.ask("Add socks")
    assert "Still working" in session.ask("Another one")["text"]
    session.decide(False)


def test_a_crash_becomes_an_error_and_the_session_lives_on():
    def broken(history):
        raise RuntimeError("no connection")
    session = server.Session(model=broken)
    reply = session.ask("Hi")
    assert reply["type"] == "error" and "RuntimeError" in reply["text"]
    session.model = says("Back")
    assert session.ask("Hi again")["text"] == "Back"


# --- over HTTP ---

@pytest.fixture
def running():
    """A real server on a free port, with a fake model behind it."""
    session = server.Session(model=says("Hello over HTTP"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(session, "secret-token"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def post(url, body, token="secret-token"):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Steward-Token"] = token
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def test_the_page_is_served_with_the_token_filled_in(running):
    with urllib.request.urlopen(running + "/") as response:
        page = response.read().decode("utf-8")
    assert "secret-token" in page and "__TOKEN__" not in page
    assert "bilalgcm/nb-whisper-small-onnx" in page


def test_the_page_can_load_its_script_and_nothing_else(running):
    with urllib.request.urlopen(running + "/vad.js") as response:
        assert "javascript" in response.headers["Content-Type"]
        assert b"class SpeechDetector" in response.read()
    for path in ("/server.py", "/../chat.py", "/web/index.html", "/.env"):
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(running + path)
        assert error.value.code == 404


def test_ask_over_http(running):
    assert post(running + "/ask", {"question": "Hi"}) == {"type": "answer", "text": "Hello over HTTP", "notes": []}


@pytest.mark.parametrize("token", [None, "wrong"])
def test_calls_without_the_right_token_are_refused(running, token):
    with pytest.raises(urllib.error.HTTPError) as error:
        post(running + "/ask", {"question": "Hi"}, token=token)
    assert error.value.code == 403


def test_unknown_paths_are_not_found(running):
    with pytest.raises(urllib.error.HTTPError) as error:
        post(running + "/delete-everything", {})
    assert error.value.code == 404


def test_quit_turns_the_server_off():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(server.Session(model=says("Hi")), "secret-token"))
    loop = threading.Thread(target=httpd.serve_forever, daemon=True)
    loop.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    with pytest.raises(urllib.error.HTTPError) as error:
        post(url + "/quit", {}, token="wrong")
    assert error.value.code == 403 and loop.is_alive()  # only our own page may turn it off
    assert post(url + "/quit", {}) == {"type": "bye"}
    loop.join(timeout=5)
    assert not loop.is_alive()
    httpd.server_close()


def test_the_graph_has_the_notes_and_their_links(running):
    graph = post(running + "/graph", {})
    ids = {node["id"] for node in graph["nodes"]}
    assert "Projects/Cabin renovation.md" in ids
    assert ["People/Olav Solberg.md", "Projects/Cabin renovation.md"] in graph["links"]
    assert all(a in ids and b in ids for a, b in graph["links"])


def test_the_graph_leaves_out_hidden_folders(monkeypatch):
    private = tools.VAULT / "Private"
    private.mkdir()
    (private / "Secret.md").write_text("See [[Goals 2027]].", encoding="utf-8")
    monkeypatch.setattr(tools, "HIDDEN", {"private"})
    graph = tools.link_graph()
    assert not any("Secret" in node["id"] for node in graph["nodes"])
    assert not any("Private/Secret.md" in link for link in graph["links"])


def test_links_are_matched_like_obsidian(tmp_path, monkeypatch):
    tmp_path = tmp_path / "small"
    tmp_path.mkdir()
    monkeypatch.setattr(tools, "VAULT", tmp_path)
    (tmp_path / "A.md").write_text("[[B|shown]] [[sub/C#Heading]] [[Missing]] [[A]]", encoding="utf-8")
    (tmp_path / "B.md").write_text("", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "C.md").write_text("[[b]]", encoding="utf-8")
    assert tools.link_graph()["links"] == [["A.md", "B.md"], ["A.md", "sub/C.md"], ["B.md", "sub/C.md"]]


def test_the_answer_lists_the_notes_steward_read():
    read = {"call_id": "r1", "name": "read_note", "arguments": json.dumps({"path": NOTE})}
    replies = [
        {"text": "", "tool_calls": [read], "items": [{"type": "function_call", **read}]},
        {"text": "Done", "tool_calls": [], "items": [{"role": "assistant", "content": "Done"}]},
    ]
    session = server.Session(model=lambda history: replies.pop(0))
    assert session.ask("What is in my loose thoughts?")["notes"] == [NOTE]


def test_the_page_can_load_the_graph_script(running):
    with urllib.request.urlopen(running + "/graph.js") as response:
        assert b"class VaultGraph" in response.read()
