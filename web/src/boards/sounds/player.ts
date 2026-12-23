// Plays the sound of a board's toy beside the voice calls, in their context.
// A call always wins (`Beside` in audio.ts): this ducks while one is made,
// leaves the last voice free, and gives its own up the moment a call needs it.
// One sound is heard at a time, and one that is late is dropped.
import type { Beside } from "../../audio";
import { prefersReducedMotion } from "../../motion";
import type { BoardId } from "../registry";
import { soundHost } from "./host";
import type { SoundHost } from "./host";
import { MANIFEST, fileOf, soundFor } from "./manifest";
import type { Sound, SoundFile } from "./manifest";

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
/** Failed fetches of one board's file before it is let be. */
const TRIES = 3;
/** The least that counts as heard (-40 dBFS), and how far into the file to look for it. */
const HEARD = 0.01;
const LOOK_S = 0.5;

/** A board's file, decoded, and how many ms later than written its takes lie in it. */
interface Pack { file: SoundFile; buffer: AudioBuffer; shift: number }

/** Decoded, or on their way; one that failed is not kept. */
const packs = new Map<BoardId, Promise<Pack | null>>();
const ready = new Map<BoardId, Pack>();
const failed = new Map<BoardId, number>();
/** The next take of each sound. */
const turns = new Map<string, number>();
/** What is heard or about to be, the oldest first. */
const playing = new Map<AudioBufferSourceNode, GainNode>();
let out: { c: AudioContext; gain: GainNode } | null = null;
let ducked = false;
/** Bumped by each sound asked for and each stop: one still waiting for its file from before is dropped. */
let asked = 0;

const GIVE_WAY: Beside = {
  calling: duck,
  // one still fading out leaves a voice for the call after this one
  room: (free) => { keep(free > 1 ? free - 1 : free); },
  stop: () => { asked++; for (const node of [...playing.keys()]) cut(node); },
};
let heardBy: SoundHost | null = null;
/** The page's audio while sounds are on, this giving way to its calls from the first time it is asked for. */
function attached(): SoundHost | null {
  const host = soundHost();
  if (host && host !== heardBy) {
    heardBy = host;
    host.playBeside(GIVE_WAY);
    host.subscribeMuted((muted) => { if (muted) hushSounds(); });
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

/** Fetches and decodes `board`'s file once; null, and nothing fetched, with
 *  Sound off or for a board with none. Never rejects. */
export function loadSounds(board: BoardId): Promise<Pack | null> {
  const file = MANIFEST[board];
  const known = packs.get(board);
  if (known) return known;
  const host = attached();
  if (!file || !host || host.isMuted() || (failed.get(board) ?? 0) >= TRIES) return Promise.resolve(null);
  const loading = host.fetchBeside(fileOf(board, file.v)).then((buffer): Pack => {
    const pack = { file, buffer, shift: shiftOf(buffer, file.first) };
    ready.set(board, pack);
    return pack;
  }).catch(() => {
    failed.set(board, (failed.get(board) ?? 0) + 1);
    packs.delete(board);
    return null;
  });
  packs.set(board, loading);
  return loading;
}

function cut(node: AudioBufferSourceNode): void {
  playing.delete(node);
  try { node.stop(); } catch { /* already over */ }
  node.disconnect();
}

/** Cuts all but the latest `n`: the oldest is one already fading out for the next. */
function keep(n: number): void {
  for (const node of [...playing.keys()].slice(0, Math.max(0, playing.size - n))) cut(node);
}

/** What is heard fades out, and nothing asked for before now still plays. */
export function hushSounds(): void {
  asked++;
  for (const [node, { gain, context }] of playing) {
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

/** The one gain every board sound goes through, in the context of now. */
function outOf(c: AudioContext): GainNode {
  if (out?.c === c) return out.gain;
  const gain = c.createGain();
  gain.gain.value = ducked ? DUCKED : 1;
  gain.connect(c.destination);
  out = { c, gain };
  return gain;
}

function start({ buffer, shift }: Pack, [name, { at, gain, takes }]: readonly [string, Sound], since: number): void {
  const now = attached()?.besideNow();
  const wait = (prefersReducedMotion() ? 0 : at) - (performance.now() - since);
  // a call may want a voice while this plays: one is always left for it, by the sound fading out too
  if (!now || now.free < 2 || wait < -LATE_MS) return;
  const { c } = now;
  hushSounds();
  keep(now.free - 2);
  const turn = turns.get(name) ?? 0;
  turns.set(name, turn + 1);
  const [from, ms] = takes[turn % takes.length];
  const node = c.createBufferSource();
  node.buffer = buffer;
  const own = c.createGain();
  own.gain.value = gain;
  node.connect(own);
  own.connect(outOf(c));
  playing.set(node, own);
  node.onended = () => { playing.delete(node); own.disconnect(); };
  const lag = Math.min(MOST_LAG_S, c.outputLatency || c.baseLatency || 0);
  node.start(c.currentTime + Math.max(0, wait / 1000 - lag), (from + shift) / 1000, ms / 1000);
}

/** Plays what `board` sounds for `when` (`Sound.when`), asked now: at its
 *  moment, or not at all. */
export function playSound(board: BoardId, when: string): void {
  const sound = soundFor(MANIFEST[board], when);
  if (!sound) return;
  const since = performance.now();
  const pack = ready.get(board);
  try {
    if (pack) { start(pack, sound, since); return; }
  } catch { return; /* silence, never a broken table */ }
  const mine = ++asked;
  loadSounds(board).then((got) => { if (got && mine === asked) start(got, sound, since); }).catch(() => {});
}

