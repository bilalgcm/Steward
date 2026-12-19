# Steward

A personal agent on top of an Obsidian vault, built in the open, one milestone at a time.

The agent runs on the fake vault in `demo_vault/`. My real vault is private and is never part of this repo.

## Status

Milestone 1 is done: the agent answers questions from the demo vault with three read-only tools.

Milestone 2 is written: three write tools (create a note, add to a note, replace text in a note). The agent shows each change as a diff and writes nothing until I type `y`. A no goes back to the model as the tool result.

Milestone 3 is written: memory. Short term is the message history of the session, cut to the newest 20 questions. Long term is `memory.md`, a small file of facts that Steward adds to with `remember`, cleans up with `forget`, and gets back in its instructions in every session.

Milestone 4 is written: automated evaluation. `evals/cases.json` holds questions with known answers from the demo vault. One command runs them all against the real model and scores each one. The newest results are in [`evals/results.md`](evals/results.md).

Milestone 5 is written: a second agent, the checker, reviews every answer against the tool results before I see it. If it finds a problem, such as a fact that is in no note or a change that was claimed but not made, the first agent gets one retry.

Milestone 6 is written: voice. A local web page records my voice, turns Norwegian speech into text in the browser with my own NB-Whisper model, sends the text to the agent and shows the answer. With an Azure Speech key in `.env`, the answer is also read aloud by a neural Norwegian voice. Note changes are shown on the page and wait for a yes, by button or by voice.

## Roadmap

Each milestone ships on its own.

1. **Vault agent in the terminal.** Three read-only tools on the demo vault: list notes, search notes, read note. The message history lives in my own code, and the model call sits behind one function so the provider can be swapped.
2. **Write tool with approval.** The agent proposes a note change and waits for a yes. (Human in the loop.)
3. **Memory.** Short term in the session, long term across sessions.
4. **Automated evaluation.** A test set with known answers on the demo vault, scored by a script.
5. **A second agent that checks the first one's work.** (Maker-checker.)
6. **Norwegian voice in**, using my own speech model ([bilalgcm/nb-whisper-small-onnx](https://huggingface.co/bilalgcm/nb-whisper-small-onnx)).

## Layout

```
steward/
  chat.py          the agent loop (terminal)
  tools.py         the tools the agent can call
  memory.py        long-term memory, kept in memory.md
  checker.py       the second agent that reviews each answer
  server.py        local web server for the voice page
  speech.py        text to speech with an Azure neural voice
  web/index.html   the voice page: speech to text, text to speech
  web/vad.js       notices when you start and stop talking
  web/graph.js     the vault as a living graph behind the voice page
  evaluate.py      runs the evaluation and scores it
  evaluate_checker.py  tests the checker with answers that are wrong on purpose
  instructions.md  the system prompt
demo_vault/        fake notes the agent works on
evals/             the evaluation cases and the newest results
tests/             tests the tools have to pass
mac/Steward.app    one-click start on a Mac: server in the background, page in its own window
```

## Setup

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Then fill in `.env` with your own values. `.env` is ignored by git.

## Run the agent

```
python -m steward.chat
```

Ask something the demo vault can answer, for example "When is the half marathon?". Each tool call is printed as it happens.

To try a change, ask for one, for example "Add to the half marathon note that I ran 18 km today". Steward shows the change and waits for `y`.

## Use it on your own vault

By default everything runs on the demo vault. To point Steward at a real Obsidian vault, add its folder to `.env`:

```
STEWARD_VAULT=~/path/to/your/vault
```

The terminal chat and the voice page print which vault they are working on when they start.

- The path lives only in `.env`, which git ignores. No real note is ever part of this repo.
- A folder named `Private` is off limits: the tools refuse to list, search, read or change it. `STEWARD_HIDDEN=Private,Journal` changes which folders that covers. Folders that start with a dot, such as `.obsidian`, are always off limits.
- If the vault has a `CLAUDE.md` in its root, Steward follows the rules in it.
- Every change to a note still waits for a yes, and there is no tool that deletes a note.
- The tests and the evaluation always use the demo vault.
- The text of the notes Steward reads is sent to the model provider, and spoken answers to the speech provider.

## Talk to it

```
python -m steward.server
```

This opens a page at `http://127.0.0.1:8765`. Use Chrome. The first time, the page downloads the speech model, which takes a while. Press **Start conversation** and just talk, in Norwegian. The page notices when you stop talking, Steward answers, and then it listens again, like a call. **Talk once** is the manual way: press, ask, press again. The answer is shown on the page. You can also type.

Spoken answers are optional. Put `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` from an Azure Speech resource in `.env`, and the page reads each answer aloud with a neural voice. `python -m steward.speech` lists the Norwegian voices, and `python -m steward.speech nb-NO-PernilleNeural "Hei"` plays one. Pick one with `AZURE_SPEECH_VOICE`. Without the key the page stays silent.

The speech model runs in the browser, so your voice stays on the machine. Only the text goes to the agent, and the answer text goes to Azure Speech if spoken answers are on. The server only accepts calls from this machine and from its own page.

Add `--no-checker` for faster answers.

### Open it from the Dock (Mac)

`mac/Steward.app` starts Steward with one click. Drag it from Finder to the Dock and leave the app itself in the repo, because it finds the code next to it. A click starts the server in the background if it is not running yet, and opens the page in its own Chrome window, without tabs or an address bar. **Turn off Steward** at the bottom of the page stops the server; otherwise it stops when the Mac restarts. The server's output goes to `mac/Steward.log`.

Behind the page, the vault is drawn as a graph of notes and links, like Obsidian's graph view. The notes Steward used for an answer light up for a few seconds. Hidden folders are left out of it.

Nothing listens until you open the window and start talking. There is no wake word.

## Run the evaluation

```
python -m steward.evaluate
```

This asks the real model every question in `evals/cases.json`, so it needs the keys in `.env` and takes a few minutes. Each case starts with an empty history, an empty memory and its own copy of the demo vault. A case checks the answer, the tools that were called, and for write cases what is in the note afterwards.

To run only some cases, give their ids: `python -m steward.evaluate race-date roof-split`.

The checker is on by default. `python -m steward.evaluate --no-checker` runs the first agent alone, so the two runs can be compared.

The checker has its own evaluation, because a checker that says ok to everything looks the same as a good one when the answers are right. `python -m steward.evaluate_checker` hands it prepared answers, some wrong on purpose, and counts how many bad ones it catches and how many good ones it leaves alone. Results: [`evals/checker_results.md`](evals/checker_results.md).

The tests below check the code with a fake model. The evaluation checks how the real model behaves.

## Run the tests

```
pytest
```

## The demo vault

`demo_vault/` holds the notes of Ingrid Solberg, a made-up landscape architect in Trondheim. Every person, date and number in it is invented. The notes link to each other with `[[links]]`, like a real Obsidian vault.
