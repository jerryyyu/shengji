// What each sound file holds: a board's, the gift's, or a round won. `manifest.json` names each sound, what
// plays it and where its takes lie in the file; `scripts/board_sounds.mjs`
// cuts the files and fills in all that is measured, so new audio is new files
// and new numbers, and no code.
import raw from "./manifest.json";
import type { BoardId } from "../registry";

export interface Sound {
  /** What plays it: `spot/act` for an act a tap starts, a hop's too
   *  (`prop-lantern/poke`); in the gift's file a part of its opening; `won` and `game` for a round and a game won. */
  when: readonly string[];
  /** Ms into the act at which it starts, to land where the act shows it. */
  at: number;
  /** How loud, 1 as it was made. */
  gain: number;
  /** The rendered takes' name (`<from>_0.wav`, ...), which the script reads. */
  from: string;
  /** The part of the take that is used, `[start, length]` in ms; all of it when absent. */
  cut?: readonly number[];
  /** The loudest any take gets, decoded, in dBFS. */
  peak: number;
  /** `[start, length]` of each take, in ms into the file; they are taken in turn. */
  takes: readonly (readonly number[])[];
}

export interface SoundFile {
  /** The file's own hash: part of its address, so a new one is fetched once and an old one never again. */
  v: string;
  /** Its bit rate where the usual one will not do: many sharp knocks come back smeared, and louder than they went in. */
  kbps?: number;
  /** Ms at which the file is first heard: what a decoder adds in front moves it. */
  first: number;
  sounds: Readonly<Record<string, Sound>>;
}

/** Whose sounds: a board's, those of Winter Pines' gift (`gift/sound.ts`), or a round won, at every table (`useWinSound.ts`). */
export type SoundSet = BoardId | "gift" | "round";
export type Manifest = Partial<Record<SoundSet, SoundFile>>;
export const MANIFEST: Manifest = raw;

export const fileOf = (board: SoundSet, v: string): string => `/sounds/boards/${board}.m4a?v=${v}`;

export const soundFor = (file: SoundFile | undefined, when: string): readonly [string, Sound] | undefined =>
  Object.entries(file?.sounds ?? {}).find(([, s]) => s.when.includes(when));
