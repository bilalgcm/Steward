"""Text to speech with an Azure neural voice, so the spoken answers sound like a person.

The voice page asks the server for audio (POST /speak), the server calls Azure here, and the
page plays the MP3 it gets back. The key stays in .env on the server and never reaches the page.

Needs in .env:
  AZURE_SPEECH_KEY      the key of an Azure Speech resource
  AZURE_SPEECH_REGION   the region of that resource, for example norwayeast
Optional:
  AZURE_SPEECH_VOICE    the Norwegian voice. Default: nb-NO-PernilleNeural
  AZURE_SPEECH_VOICE_EN the English voice.   Default: en-GB-RyanNeural

Without the key and region, the voice page stays silent.

Hear the voices from the terminal (from the repo root):
  python -m steward.speech                 lists the Norwegian voices in your region
  python -m steward.speech nb-NO-FinnNeural "Hei, jeg er Steward."   plays one
"""
import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# Python from python.org on a Mac does not know which certificates to trust, so a plain HTTPS
# call fails with CERTIFICATE_VERIFY_FAILED. truststore makes Python use the Mac's own list.
try:
    import truststore
    SSL_CONTEXT = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
except ImportError:
    SSL_CONTEXT = ssl.create_default_context()

DEFAULT_VOICES = {"no": "nb-NO-PernilleNeural", "en": "en-GB-RyanNeural"}
MAX_CHARACTERS = 1500  # spoken answers are short. This stops a runaway answer from costing money.
TIMEOUT = 20  # seconds


def _setting(name):
    return os.getenv(name, "").strip()


def is_configured():
    return bool(_setting("AZURE_SPEECH_KEY") and _setting("AZURE_SPEECH_REGION"))


def voice_for(language):
    """The voice to use for "no" or "en"."""
    if language == "en":
        return _setting("AZURE_SPEECH_VOICE_EN") or DEFAULT_VOICES["en"]
    return _setting("AZURE_SPEECH_VOICE") or DEFAULT_VOICES["no"]


def build_ssml(text, voice):
    """Wrap the text in SSML, the XML format Azure wants. escape() makes < > & in the text harmless."""
    locale = "-".join(voice.split("-")[:2])  # "nb-NO-FinnNeural" -> "nb-NO"
    return (f"<speak version='1.0' xml:lang='{escape(locale)}'>"
            f"<voice name='{escape(voice)}'>{escape(text[:MAX_CHARACTERS])}</voice></speak>")


def _call(path, data=None, extra_headers=None):
    url = f"https://{_setting('AZURE_SPEECH_REGION')}.tts.speech.microsoft.com/cognitiveservices/{path}"
    headers = {"Ocp-Apim-Subscription-Key": _setting("AZURE_SPEECH_KEY"), "User-Agent": "steward"}
    headers.update(extra_headers or {})
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=TIMEOUT, context=SSL_CONTEXT) as response:
        return response.read()


def speak(text, language="no", voice=None):
    """Turn text into speech. Returns the audio as MP3 bytes."""
    if not is_configured():
        raise RuntimeError("AZURE_SPEECH_KEY and AZURE_SPEECH_REGION are not set in .env")
    if not text.strip():
        raise ValueError("There is no text to speak")
    ssml = build_ssml(text, voice or voice_for(language))
    return _call("v1", data=ssml.encode("utf-8"), extra_headers={
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3",
    })


def list_voices(locale_prefix="nb-"):
    """The names of the voices the region offers for a language."""
    voices = json.loads(_call("voices/list"))
    return sorted(v["ShortName"] for v in voices if v["Locale"].startswith(locale_prefix))


def main():
    if not is_configured():
        sys.exit("Set AZURE_SPEECH_KEY and AZURE_SPEECH_REGION in .env first.")
    try:
        _main()
    except urllib.error.HTTPError as error:
        hints = {401: "The key does not fit the region. Check both in .env against Keys and Endpoint in the portal.",
                 400: "Azure did not accept the request. Is the voice name spelled right?",
                 429: "Too many requests, or the free quota is used up."}
        sys.exit(f"Azure answered {error.code}. {hints.get(error.code, error.reason)}")
    except urllib.error.URLError as error:
        sys.exit(f"Could not reach Azure: {error.reason}. Is AZURE_SPEECH_REGION spelled right?")


def _main():
    if len(sys.argv) < 2:
        print("Norwegian voices in your region:")
        for name in list_voices():
            print(f"  {name}")
        print('\nHear one:  python -m steward.speech nb-NO-PernilleNeural "Hei, jeg er Steward."')
        return
    voice = sys.argv[1]
    text = sys.argv[2] if len(sys.argv) > 2 else "Hei, jeg er Steward. Slik høres denne stemmen ut."
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as file:
        file.write(speak(text, voice=voice))
    print(f"Playing {voice}...")
    subprocess.run(["afplay", file.name], check=False)  # afplay is the Mac's built-in audio player


if __name__ == "__main__":
    main()
