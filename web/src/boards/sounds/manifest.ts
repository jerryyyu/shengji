// What each sound file holds: one for each board, one for the app's own pages
// and buttons (`app`), one for the gift. `manifest.json` names each sound, what
// plays it and where its takes lie in the file; `scripts/board_sounds.mjs`
// cuts the files and fills in all that is measured, so new audio is new files
// and new numbers, and no code.
import raw from "./manifest.json";
import type { BoardId } from "../registry";

export interface Sound {
  /** What plays it: `spot/act` for an act a tap starts, a hop's too
   *  (`prop-lantern/poke`), or `won` for a round won; in the app's file `page` and
   *  `start` (`pageSound.ts`), in the gift's the parts of its opening. */
  when: readonly string[];
  /** Ms into the act (or from its moment) at which it starts, to land where it is shown. */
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

/** A board, or a set that gives way to a board's sounds. */
export type SoundSet = BoardId | "app" | "gift";
export const givesWay = (set: SoundSet): boolean => set === "app" || set === "gift";

export type Manifest = Partial<Record<SoundSet, SoundFile>>;
export const MANIFEST: Manifest = raw;

export const fileOf = (board: SoundSet, v: string): string => `/sounds/boards/${board}.m4a?v=${v}`;

export const soundFor = (file: SoundFile | undefined, when: string): readonly [string, Sound] | undefined =>
  Object.entries(file?.sounds ?? {}).find(([, s]) => s.when.includes(when));
