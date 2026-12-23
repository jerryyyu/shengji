// Plays the sounds beside the voice calls, in their context: a board's toy, and
// the app's own (a page, Play, the gift), which give way to a toy's.
// A call always wins: this ducks while one is made (`Beside`), and audio.ts,
// which starts every sound, cuts this one wherever it would leave no voice free.
// One of each kind is heard at a time, and one that is late is dropped.
import type { Beside } from "../../audio";
import { prefersReducedMotion } from "../../motion";
import { soundHost } from "./host";
import type { SoundHost } from "./host";
import { MANIFEST, fileOf, givesWay, soundFor } from "./manifest";
import type { Sound, SoundFile, SoundSet } from "./manifest";

/** A sound that could only start this long after its moment is dropped. */
const LATE_MS = 50;
/** How loud a board is under a call, and the time constants down and back up. */
const DUCKED = 0.25;
const DOWN_S = 0.01;
const UP_S = 0.05;
const UP_AFTER_S = 0.15;
/** How long one takes to fade out for the next. */
const FADE_S = 0.02;
/** The most of the output's own delay that is made up for. */
const MOST_LAG_S = 0.05;
/** Failed fetches of one file before it is let be. */
const TRIES = 3;
/** The least that counts as heard (-40 dBFS), and how far into the file to look for it. */
const HEARD = 0.01;
const LOOK_S = 0.5;

/** A file, decoded, and how many ms later than written its takes lie in it. */
interface Pack { set: SoundSet; file: SoundFile; buffer: AudioBuffer; shift: number }

/** Decoded, or on their way; one that failed is not kept. */
const packs = new Map<SoundSet, Promise<Pack | null>>();
const ready = new Map<SoundSet, Pack>();
const failed = new Map<SoundSet, number>();
/** The next take of each sound. */
const turns = new Map<string, number>();
/** What is heard or about to be. */
const playing = new Map<AudioBufferSourceNode, { gain: GainNode; set: SoundSet }>();
let out: { c: AudioContext; gain: GainNode } | null = null;
let ducked = false;
/** Bumped by each sound asked for of its kind and each stop: one still waiting for its file from before is dropped. */
const asked = { toy: 0, last: 0 };
const kindOf = (set: SoundSet): keyof typeof asked => (givesWay(set) ? "last" : "toy");

const GIVE_WAY: Beside = {
  calling: duck,
  stop: () => { asked.toy++; asked.last++; },
};
let heardBy: SoundHost | null = null;
/** The page's audio while sounds are on, this giving way to its calls from the first time it is asked for. */
function attached(): SoundHost | null {
  const host = soundHost();
  if (host && host !== heardBy) {
    heardBy = host;
    host.playBeside(GIVE_WAY);
    host.subscribeMuted((muted) => { if (muted) for (const set of ["classic", "app"] as const) hushSounds(set); });
  }
  return host;
}

/** What the decoder put in front of the file: some give an encoder's delay as silence. */
function shiftOf(buffer: AudioBuffer, first: number): number {
  const data = buffer.getChannelData(0);
  const look = Math.min(data.length, Math.round(LOOK_S * buffer.sampleRate));
  for (let i = 0; i < look; i++) if (Math.abs(data[i]) >= HEARD) return (i * 1000) / buffer.sampleRate - first;
  return 0;
}

/** Fetches and decodes the file of `set` once; null, and nothing fetched, with
 *  Sound off or for a set with none. Never rejects. */
export function loadSounds(set: SoundSet): Promise<Pack | null> {
  const file = MANIFEST[set];
  const known = packs.get(set);
  if (known) return known;
  const host = attached();
  if (!file || !host || host.isMuted() || (failed.get(set) ?? 0) >= TRIES) return Promise.resolve(null);
  const loading = host.fetchBeside(fileOf(set, file.v)).then((buffer): Pack => {
    const pack = { set, file, buffer, shift: shiftOf(buffer, file.first) };
    ready.set(set, pack);
    return pack;
  }).catch(() => {
    failed.set(set, (failed.get(set) ?? 0) + 1);
    packs.delete(set);
    return null;
  });
  packs.set(set, loading);
  return loading;
}

/** What is heard of `set`'s kind fades out, and nothing asked for before now still plays. */
export function hushSounds(set: SoundSet): void {
  const kind = kindOf(set);
  asked[kind]++;
  for (const [node, { gain: { gain, context }, set: its }] of playing) {
    if (kindOf(its) !== kind) continue;
    const t = context.currentTime;
    gain.setValueAtTime(gain.value, t);
    gain.linearRampToValueAtTime(0, t + FADE_S);
    node.stop(t + FADE_S);
  }
}

function duck(on: boolean): void {
  ducked = on;
  if (!out) return;
  const { c, gain: { gain } } = out;
  gain.cancelScheduledValues(c.currentTime);
  if (on) gain.setTargetAtTime(DUCKED, c.currentTime, DOWN_S);
  else gain.setTargetAtTime(1, c.currentTime + UP_AFTER_S, UP_S);
}

/** The one gain all of these go through, in the context of now. */
function outOf(c: AudioContext): GainNode {
  if (out?.c === c) return out.gain;
  const gain = c.createGain();
  gain.gain.value = ducked ? DUCKED : 1;
  gain.connect(c.destination);
  out = { c, gain };
  return gain;
}

function start({ set, buffer, shift }: Pack, [name, { at, gain, takes }]: readonly [string, Sound], since: number): void {
  const host = attached();
  const c = host?.besideNow();
  const wait = (prefersReducedMotion() ? 0 : at) - (performance.now() - since);
  if (!host || !c || wait < -LATE_MS) return;
  hushSounds(set);
  const key = `${set}/${name}`;
  const turn = turns.get(key) ?? 0;
  turns.set(key, turn + 1);
  const [from, ms] = takes[turn % takes.length];
  const node = c.createBufferSource();
  node.buffer = buffer;
  const own = c.createGain();
  own.gain.value = gain;
  node.connect(own);
  own.connect(outOf(c));
  playing.set(node, { gain: own, set });
  const lag = Math.min(MOST_LAG_S, c.outputLatency || c.baseLatency || 0);
  const ahead = Math.max(0, wait / 1000 - lag);
  host.startBeside(node, ahead * 1000 + ms, {
    start: () => { node.start(c.currentTime + ahead, (from + shift) / 1000, ms / 1000); },
    onFree: () => { playing.delete(node); own.disconnect(); },
    last: givesWay(set),
  });
}

/** Plays what `set` has for `when` (`Sound.when`), asked now, `in_` ms from its
 *  moment: then, or not at all. */
export function playSound(set: SoundSet, when: string, in_ = 0): void {
  const sound = soundFor(MANIFEST[set], when);
  if (!sound) return;
  const since = performance.now() + in_;
  const pack = ready.get(set);
  try {
    if (pack) { start(pack, sound, since); return; }
  } catch { return; /* silence, never a broken page */ }
  const mine = ++asked[kindOf(set)];
  loadSounds(set).then((got) => { if (got && mine === asked[kindOf(set)]) start(got, sound, since); }).catch(() => {});
}
