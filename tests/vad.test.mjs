// Tests for the speech detector. Needs Node. Run with:  node --test tests/vad.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { SpeechDetector } from "../steward/web/vad.js";

const STEP = 50;      // ms between measurements, like the page
const QUIET = 0.003;  // a quiet room
const LOUD = 0.08;    // someone talking

// Feed the same loudness for a while and collect what the detector reported.
function run(detector, loudness, ms) {
  const events = [];
  for (let t = 0; t < ms; t += STEP) {
    const event = detector.feed(loudness, STEP);
    if (event !== "none") events.push(event);
  }
  return events;
}

test("silence reports nothing", () => {
  assert.deepEqual(run(new SpeechDetector(), QUIET, 5000), []);
});

test("speech then silence gives start and end", () => {
  const detector = new SpeechDetector();
  run(detector, QUIET, 1000);
  assert.deepEqual(run(detector, LOUD, 2000), ["start"]);
  assert.deepEqual(run(detector, QUIET, 2000), ["end"]);
  assert.equal(detector.speaking, false);
});

test("a pause shorter than the limit does not end the utterance", () => {
  const detector = new SpeechDetector();
  run(detector, LOUD, 1000);
  assert.deepEqual(run(detector, QUIET, 800), []);       // thinking
  assert.deepEqual(run(detector, LOUD, 1000), []);       // goes on talking
  assert.deepEqual(run(detector, QUIET, 2000), ["end"]);
});

test("a short click never starts an utterance", () => {
  const detector = new SpeechDetector();
  run(detector, QUIET, 500);
  assert.deepEqual(run(detector, LOUD, 100), []);
  assert.deepEqual(run(detector, QUIET, 3000), []);
});

test("a short sound that did start is reported as noise, not as speech", () => {
  const detector = new SpeechDetector();
  assert.deepEqual(run(detector, LOUD, 250), ["start"]);
  assert.deepEqual(run(detector, QUIET, 2000), ["noise"]);
});

test("very long speech is cut before the model's limit", () => {
  const detector = new SpeechDetector();
  assert.deepEqual(run(detector, LOUD, 40000).slice(0, 2), ["start", "end"]);
});

test("it adapts to a noisy room", () => {
  const detector = new SpeechDetector();
  const fan = 0.02;  // louder than the lowest threshold
  run(detector, fan, 20000);            // may trigger at first, then it learns the room
  detector.reset();
  assert.deepEqual(run(detector, fan, 5000), []);          // the fan alone is no longer speech
  assert.deepEqual(run(detector, 0.2, 1000), ["start"]);   // a voice over the fan still is
});

test("it can be used again after an utterance", () => {
  const detector = new SpeechDetector();
  for (let i = 0; i < 3; i++) {
    assert.deepEqual(run(detector, LOUD, 1000), ["start"]);
    assert.deepEqual(run(detector, QUIET, 2000), ["end"]);
  }
});

test("during the warm-up it only learns the room", () => {
  const detector = new SpeechDetector({ warmupMs: 800 });
  const hum = 0.03;  // a noisy room, loud enough to pass for speech without the warm-up
  assert.deepEqual(run(detector, hum, 800), []);
  assert.deepEqual(run(detector, hum, 2000), []);          // the room alone is not speech
  assert.deepEqual(run(detector, 0.3, 1000), ["start"]);   // a voice still is
});
