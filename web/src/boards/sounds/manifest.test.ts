// The shipped sound files and what the manifest says of them.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { BOARDS } from "../registry";
import { hopsOf } from "../props";
import { MANIFEST, soundFor } from "./manifest";
import type { SoundFile, SoundSet } from "./manifest";

const DIR = join(dirname(fileURLToPath(import.meta.url)), "../../../public/sounds/boards");
/** The most a player downloads for one board. */
const MOST_BYTES = 60_000;
/** The loudest a sound may decode, in dBFS: the encoder can make a sharp one louder than it was made. */
const LOUDEST_DB = -6;
const FILES = Object.entries(MANIFEST) as [SoundSet, SoundFile][];
const read = (board: string) => readFileSync(join(DIR, `${board}.m4a`));

/** Ms of sound in an MPEG-4 file, by its `mvhd` box. */
function lengthOf(b: Buffer): number {
  const at = b.indexOf("mvhd", 0, "latin1");
  return b[at + 4] === 1 ? (Number(b.readBigUInt64BE(at + 28)) * 1000) / b.readUInt32BE(at + 24) : (b.readUInt32BE(at + 20) * 1000) / b.readUInt32BE(at + 16);
}

it("every file has its entry, and every entry its file", () => {
  expect(readdirSync(DIR).sort()).toEqual(FILES.map(([board]) => `${board}.m4a`).sort());
});

describe.each(FILES)("%s", (board, file) => {
  const sounds = Object.entries(file.sounds);

  it("is the file the manifest was measured from, and small", () => {
    const bytes = read(board);
    expect(createHash("sha256").update(bytes).digest("hex").slice(0, 10)).toBe(file.v);
    expect(bytes.length).toBeLessThanOrEqual(MOST_BYTES);
  });

  it("holds every take whole, none over another", () => {
    const takes = sounds.flatMap(([, s]) => s.takes).toSorted((a, b) => a[0] - b[0]);
    let over = 0;
    for (const [start, ms] of takes) {
      expect(start).toBeGreaterThanOrEqual(over);
      expect(ms).toBeGreaterThan(0);
      over = start + ms;
    }
    expect(over).toBeLessThanOrEqual(lengthOf(read(board)));
    expect(file.first).toBeGreaterThanOrEqual(takes[0][0]);
  });

  it("does not clip, as loud as each sound is played", () => {
    for (const [name, { peak, gain, takes }] of sounds) {
      expect(takes.length, name).toBeGreaterThan(0);
      expect(peak, name).toBeLessThan(0);
      expect(peak + 20 * Math.log10(gain), name).toBeLessThanOrEqual(LOUDEST_DB);
    }
  });

  // the decoder is macOS's own; the hash above holds the measured numbers to the file elsewhere
  it.skipIf(!existsSync("/usr/bin/afconvert"))("decodes to what was measured", () => {
    const wav = join(mkdtempSync(join(tmpdir(), "sounds-")), "a.wav");
    execFileSync("/usr/bin/afconvert", ["-f", "WAVE", "-d", "LEF32@44100", "-c", "1", join(DIR, `${board}.m4a`), wav]);
    const b = readFileSync(wav);
    const from = b.indexOf("data", 0, "latin1") + 8;
    const at = (ms: number) => from + 4 * Math.round(ms * 44.1);
    for (const [name, { takes, peak }] of sounds) {
      let loudest = 0;
      for (const [start, ms] of takes) for (let i = at(start); i < at(start + ms); i += 4) loudest = Math.max(loudest, Math.abs(b.readFloatLE(i)));
      expect(20 * Math.log10(loudest), name).toBeCloseTo(peak, 0);
    }
  });

  it.skipIf(board === "gift" || board === "round")("names acts a tap starts on this board, one sound to each", async () => {
    const { drawn } = BOARDS.find((b) => b.id === board)!;
    if (drawn.kind === "undrawn") throw new Error("no art");
    const art = (await drawn.load()).default;
    const taps = new Set([...hopsOf(art).map((h) => `${h.id}/poke`),
      ...art.widgets.flatMap((w) => Object.values(w.states).flatMap(({ on }) => (on.tap ? [`${w.slot}/${on.tap.act}`] : [])))]);
    const named = sounds.flatMap(([, s]) => s.when);
    expect(named.filter((when) => !taps.has(when))).toEqual([]);
    expect(new Set(named).size).toBe(named.length);
  });

});

it("a round and a game won have a sound each, no longer than a second and a half and two and a half", () => {
  const long = (when: string) => Math.max(...soundFor(MANIFEST.round, when)![1].takes.map(([, ms]) => ms));
  expect(long("won")).toBeLessThanOrEqual(1500);
  expect(long("game")).toBeLessThanOrEqual(2500);
});
