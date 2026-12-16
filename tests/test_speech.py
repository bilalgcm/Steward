"""Tests for text to speech. Azure is never called: a fake stands in for the network."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from steward import server, speech


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", "test-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "norwayeast")
    monkeypatch.delenv("AZURE_SPEECH_VOICE", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_VOICE_EN", raising=False)


@pytest.fixture
def not_configured(monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", "")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "")


@pytest.fixture
def fake_azure(monkeypatch):
    """Catch the request that would go to Azure and answer with fake audio."""
    sent = {}

    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b"fake-mp3"

    def urlopen(request, timeout=None, context=None):
        sent.update(url=request.full_url, headers={k.lower(): v for k, v in request.header_items()},
                    body=request.data.decode("utf-8") if request.data else None)
        return Response()

    monkeypatch.setattr(speech.urllib.request, "urlopen", urlopen)
    return sent


def test_ssml_names_the_voice_and_its_language():
    ssml = speech.build_ssml("Hei", "nb-NO-FinnNeural")
    assert "xml:lang='nb-NO'" in ssml and "name='nb-NO-FinnNeural'" in ssml and ">Hei<" in ssml


def test_ssml_makes_special_characters_harmless():
    ssml = speech.build_ssml("1 < 2 & </voice><voice name='x'>", "nb-NO-FinnNeural")
    assert "1 &lt; 2 &amp; &lt;/voice&gt;" in ssml
    assert ssml.count("<voice ") == 1


def test_long_text_is_cut():
    assert len(speech.build_ssml("x" * 10000, "nb-NO-FinnNeural")) < speech.MAX_CHARACTERS + 200


def test_voice_follows_the_language_and_the_settings(configured, monkeypatch):
    assert speech.voice_for("no") == "nb-NO-PernilleNeural"
    assert speech.voice_for("en") == "en-GB-RyanNeural"
    monkeypatch.setenv("AZURE_SPEECH_VOICE", "nb-NO-FinnNeural")
    assert speech.voice_for("no") == "nb-NO-FinnNeural"


def test_speak_calls_the_region_with_the_key_and_returns_the_audio(configured, fake_azure):
    assert speech.speak("Hei på deg", "no") == b"fake-mp3"
    assert fake_azure["url"] == "https://norwayeast.tts.speech.microsoft.com/cognitiveservices/v1"
    assert fake_azure["headers"]["ocp-apim-subscription-key"] == "test-key"
    assert fake_azure["headers"]["content-type"] == "application/ssml+xml"
    assert "mp3" in fake_azure["headers"]["x-microsoft-outputformat"]
    assert "Hei på deg" in fake_azure["body"]


def test_speak_without_settings_or_text_fails(configured, not_configured):
    with pytest.raises(RuntimeError):
        speech.speak("Hei")


def test_speak_refuses_empty_text(configured, fake_azure):
    with pytest.raises(ValueError):
        speech.speak("   ")
    assert fake_azure == {}


# --- through the server ---

@pytest.fixture
def running():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(server.Session(), "secret-token"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def post_speak(url, token="secret-token"):
    # urllib is patched by fake_azure in some tests, so use a fresh opener for our own calls
    request = urllib.request.Request(url + "/speak", data=json.dumps({"text": "Hei", "language": "no"}).encode(),
                                     headers={"Content-Type": "application/json", "X-Steward-Token": token})
    return urllib.request.build_opener().open(request)


def test_server_returns_audio(configured, fake_azure, running):
    with post_speak(running) as response:
        assert response.headers["Content-Type"] == "audio/mpeg"
        assert response.read() == b"fake-mp3"


def test_server_needs_the_token_for_speech(configured, fake_azure, running):
    with pytest.raises(urllib.error.HTTPError) as error:
        post_speak(running, token="wrong")
    assert error.value.code == 403
    assert fake_azure == {}  # Azure was never called, so a stranger cannot spend the key


def test_server_says_so_when_the_voice_is_not_set_up(not_configured, running):
    with pytest.raises(urllib.error.HTTPError) as error:
        post_speak(running)
    assert error.value.code == 502


def test_the_page_knows_if_the_voice_is_set_up(configured, running):
    page = urllib.request.build_opener().open(running + "/").read().decode("utf-8")
    assert '"yes" === "yes"' in page and "__NEURAL_VOICE__" not in page
    assert "speechSynthesis" not in page  # the browser's own voice is never used
