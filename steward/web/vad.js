// Voice activity detection: notice when someone starts talking and when they have stopped.
//
// The page measures how loud the microphone is many times a second and feeds each
// measurement to feed(). The detector answers with what just happened:
//
//   "none"   nothing new
//   "start"  the user started talking
//   "end"    the user stopped talking: time to answer
//   "noise"  it was only a short sound, such as a cough or a key press: ignore it
//
// It has no connection to the microphone or the page, so it can be tested on its own
// (see tests/vad.test.mjs).

export class SpeechDetector {
  constructor({
    startMs = 200,        // this much loud sound in a row counts as the start of speech
    endMs = 1300,         // this much quiet in a row counts as the end
    minSpeechMs = 350,    // less loud sound than this in total was only a noise
    maxMs = 25000,        // stop here at the latest: the speech model takes at most 30 seconds
    minThreshold = 0.012, // never count anything quieter than this as speech
    ratio = 3,            // speech must be this many times louder than the room
    warmupMs = 0,         // only listen to the room this long at first, to learn how loud it is
  } = {}) {
    Object.assign(this, { startMs, endMs, minSpeechMs, maxMs, minThreshold, ratio, warmupMs });
    this.noise = minThreshold / ratio;  // how loud the room is when nobody talks, learned as we go
    this.warmedMs = 0;
    this.reset();
  }

  // Forget the current utterance. What we learned about the room is kept.
  reset() {
    this.speaking = false;
    this.loudMs = 0;    // loud sound in a row, before speech has started
    this.quietMs = 0;   // quiet in a row, after speech has started
    this.spokenMs = 0;  // loud sound in total in this utterance
    this.totalMs = 0;   // how long this utterance has lasted
  }

  get threshold() {
    return Math.max(this.minThreshold, this.noise * this.ratio);
  }

  // loudness: the RMS of the latest audio samples (0 is silence, 1 is full volume).
  // ms: how much time has passed since the last call.
  feed(loudness, ms) {
    if (this.warmedMs < this.warmupMs) {  // still learning the room: follow it closely, detect nothing
      this.warmedMs += ms;
      this.noise = Math.max(this.noise, 0.8 * this.noise + 0.2 * loudness);
      return "none";
    }
    // Learn how loud the room is. A quieter moment pulls the level down fast. A louder one
    // pulls it up very slowly, so a fan is learned in some seconds but a sentence is not.
    if (loudness < this.noise) this.noise = 0.7 * this.noise + 0.3 * loudness;
    else this.noise += (loudness - this.noise) * Math.min(1, 0.00002 * ms);

    if (!this.speaking) {
      if (loudness > this.threshold) {
        this.loudMs += ms;
        if (this.loudMs >= this.startMs) {
          this.speaking = true;
          this.spokenMs = this.totalMs = this.loudMs;
          this.quietMs = 0;
          return "start";
        }
      } else {
        this.loudMs = 0;
      }
      return "none";
    }

    this.totalMs += ms;
    // Once speech has started, a lower bar keeps soft word endings inside the utterance.
    if (loudness > 0.6 * this.threshold) {
      this.quietMs = 0;
      this.spokenMs += ms;
    } else {
      this.quietMs += ms;
    }
    if (this.quietMs >= this.endMs || this.totalMs >= this.maxMs) {
      const result = this.spokenMs >= this.minSpeechMs ? "end" : "noise";
      this.reset();
      return result;
    }
    return "none";
  }
}
