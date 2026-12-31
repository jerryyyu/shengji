import { buildReplay, type Replay, type ReplayFrame } from "../replay/reducer";
import { sortKey } from "../replay/cards";
import type { WatchDoc } from "../watch/api";
import type { LiveGame } from "./data";

/** A finished round, as the board plays it back. */
export interface ShownRound {
  game: string;
  round: number;
  /** Nothing follows it: the game's last round. */
  last: boolean;
  replay: Replay;
  /** The table from the first lead: one frame a play, then the round's end. */
  frames: ReplayFrame[];
}

/** How long a frame stays at 1×: the opening hands, a play, a finished trick. */
const OPEN_MS = 1400;
const PLAY_MS = 850;
const TRICK_MS = 1700;
export function frameMs(frame: ReplayFrame, speed: number): number {
  const played = frame.winner === null ? PLAY_MS : TRICK_MS;
  return (frame.kind === "start" ? OPEN_MS : played) / speed;
}

export const teamOf = (seat: number) => seat % 2;

/** A round of a game, or null when it has none by that number to show. */
export async function readRound(game: string, round: number, signal: AbortSignal): Promise<ShownRound | null> {
  const response = await fetch(`/api/ladder/games/${game}/rounds/${round}`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error("round unavailable");
  const doc: WatchDoc = await response.json();
  if (doc.table !== game || doc.round !== round || !doc.events) return null;
  const replay = buildReplay({ game_id: game, round, seat: doc.seat ?? 0, players: doc.players ?? [], finished: true, events: doc.events });
  if (!replay.complete || replay.setup.banker === null) return null;
  return { game, round, last: !!doc.last, replay, frames: replay.frames.filter(frame => frame.kind !== "deal") };
}

/** How many rounds a game has finished; 0 when it is not there to read. */
export async function countRounds(game: string, signal: AbortSignal): Promise<number> {
  const response = await fetch(`/api/ladder/games/${game}/rounds`, { signal });
  if (response.status === 404) return 0;
  if (!response.ok) throw new Error("rounds unavailable");
  const { rounds } = await response.json();
  return rounds.length;
}

/** The games with a finished round to show, those that count before the exhibitions. */
export function watchable(games: LiveGame[]): LiveGame[] {
  const ready = games.filter(game => game.round > 1);
  return [...ready.filter(game => !game.exhibition), ...ready.filter(game => game.exhibition)];
}

export interface Trick { no: number; from: number; at: number; winner: number; points: number; cards: string[] }

/** The round's tricks: the frame each opens on, the one it ends on, and the cards that won it.
 *  The first opens on the hands before its lead. */
export function tricksOf({ frames, replay }: Pick<ShownRound, "frames" | "replay">): Trick[] {
  const high = byRank(replay);
  return frames.flatMap((frame, at) => frame.kind !== "play" || frame.winner === null ? [] : [{
    no: frame.trickNo, from: at > 4 ? at - 3 : 0, at, winner: frame.winner, points: frame.trickPoints ?? 0,
    cards: [...frame.trick?.plays.find(play => play.seat === frame.winner)?.cards ?? []].sort(high),
  }]);
}

/** Highest first, as the hands are listed. */
export const byRank = ({ setup }: Replay) => (a: string, b: string) => {
  const [x, y] = [a, b].map(code => sortKey(code, setup.trumpSuit, setup.trumpRank));
  return y[0] - x[0] || y[1] - x[1] || Number(a > b) - Number(a < b);
};

export interface Line { suit: string; cards: string[] }

/** A hand by suit, trumps ("T") first. A line stays, empty, once its suit has run out. */
export function linesOf(codes: string[], replay: Replay): Line[] {
  const { trumpSuit, trumpRank } = replay.setup;
  const sorted = [...codes].sort(byRank(replay));
  const isTrump = (code: string) => sortKey(code, trumpSuit, trumpRank)[0] === 4;
  return ["T", ...["S", "H", "C", "D"].filter(suit => suit !== trumpSuit)].map(suit => ({
    suit, cards: sorted.filter(code => suit === "T" ? isTrump(code) : !isTrump(code) && code[0] === suit),
  }));
}

/** Two of the same card side by side are one pair. */
export function pairUp(cards: string[]): string[][] {
  const groups: string[][] = [];
  for (const card of cards) {
    const last = groups.slice(-1).pop();
    if (last?.length === 1 && last[0] === card) last.push(card);
    else groups.push([card]);
  }
  return groups;
}
