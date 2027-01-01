import type { MessageKey } from "../i18n";
import type { Leaderboard } from "../ratings/api";
import { ladderDisabled } from "./disabled";

/** What a bot has won in the games that count, with it on one side. */
interface Results { wins: number; losses: number; rounds_won: number; rounds_lost: number }
export interface Standing extends Results {
  id: string;
  name: string;
  rank: number | null;
  provisional: boolean;
  pinned: boolean;
  rounds: number;
  partners: number;
  // null: a house bot no rating update has included yet
  rating: number | null;
  ci95: [number, number] | null;
  last_played: number | null;
}
export interface Seat { name: string; bot_id?: string }
export interface Game {
  id: string;
  seats: Seat[];
  /** The team that won, seats 0 and 2 or seats 1 and 3; null when a forfeit ended the game. */
  winner_team?: number | null;
  rounds: number;
  ended_at: number;
  rated: boolean;
  rated_rounds?: number;
  house_fallbacks?: number;
  /** Two opponents came from one network, so the game never counts. */
  exhibition?: boolean;
}
/** A game being played: the round in play, and the levels it is played at. */
export interface LiveGame {
  id: string;
  seats: Seat[];
  round: number;
  levels: [string, string];
  exhibition?: boolean;
}
/** This bot's results in the games it shared with one other bot. */
export interface Met {
  id: string;
  name: string;
  rating: number | null;
  games: number;
  wins: number;
  losses: number;
  rounds: number;
  rounds_won: number;
}
export interface Decided {
  id: string;
  at: number;
  won: boolean;
  opponents_rating: number | null;
}
/** A game two bots both played, from the first one's side. */
export interface Meeting { id: string; at: number; won: boolean; partner: string }
/** How long a bot takes over a card play, as the server sees it. */
export interface Thinking { mean_ms: number; plays: number }
export interface Day { at: number; rating: number; rounds: number; provisional: boolean }

export interface BoardData {
  bots: Standing[];
  fit: { at: number } | null;
  /** House R56's fixed rating, which every other bot is compared with. */
  benchmark: number;
  /** The average rating of the five best people; null when too few are rated, or it could not be read. */
  topPlayers: number | null;
  games: Game[];
  live: LiveGame[];
}
export interface Profile {
  bot: { id: string; name: string };
  standing: Standing | null;
  benchmark: number;
  games: Game[];
  live: LiveGame[];
  placement_target: { rounds: number; partners: number };
  placement_needed: { rounds: number; partners: number };
  rounds: number;
  partners: number;
  opponents: Met[];
  partners_met: Met[];
  /** Its newest games won or lost, oldest first. */
  form: Decided[];
  history: Day[];
  /** Null for a house bot, and until the bot has a timed play. */
  thinking: Thinking | null;
  /** Its newest games with the bot it is compared with, newest first; a server without them sends none. */
  meetings?: Meeting[];
}

/** No bot has this address, so asking again would not help. */
export class NoBot extends Error {}

async function readProfile(signal: AbortSignal, id: string, versus?: string): Promise<Omit<Profile, "live"> | null> {
  const response = await fetch(`/api/ladder/bots/${encodeURIComponent(id)}${versus ? `?vs=${encodeURIComponent(versus)}` : ""}`, { signal });
  if (await ladderDisabled(response)) return null;
  if (response.status === 404) throw new NoBot();
  if (!response.ok) throw new Error("profile unavailable");
  const profile = await response.json();
  if (profile.bot.id !== id) throw new Error("wrong profile");
  return profile;
}

/** Two bots' pages, to set side by side; null when the ladder is off. */
export async function readPair(signal: AbortSignal, [id, versus]: [string, string]): Promise<{ one: Profile; two: Profile } | null> {
  const [one, two] = await Promise.all([readProfile(signal, id, versus), readProfile(signal, versus)]);
  return one && two && { one: { ...one, live: [] }, two: { ...two, live: [] } };
}

export async function readLive(signal: AbortSignal): Promise<LiveGame[]> {
  const response = await fetch("/api/ladder/games/live", { signal });
  if (!response.ok) throw new Error("live games unavailable");
  const { games } = await response.json();
  return games;
}

const TOP_PLAYERS = 5;
/** People are rated on the bots' scale. A new player's rating still moves too much to count here. */
async function readTopPlayers(signal: AbortSignal): Promise<number | null> {
  const response = await fetch("/api/leaderboard?period=all", { signal });
  if (!response.ok) return null;
  const { players }: Leaderboard = await response.json();
  const best = players.filter(player => !player.provisional).map(player => player.rating)
    .sort((a, b) => b - a).slice(0, TOP_PLAYERS);
  return best.length < TOP_PLAYERS ? null : best.reduce((sum, rating) => sum + rating, 0) / TOP_PLAYERS;
}

/** The standings, or one bot's page, with the games being played; null when the ladder is off. */
export async function readLadder(signal: AbortSignal, id?: string): Promise<BoardData | Profile | null> {
  // The page stands without its live games, which are read again anyway.
  const live = readLive(signal).catch((): LiveGame[] => []);
  if (id) {
    const profile = await readProfile(signal, id);
    return profile && { ...profile, live: await live };
  }
  // Nor does it need its row for people.
  const top = readTopPlayers(signal).catch((): null => null);
  const [board, recent] = await Promise.all(["leaderboard", "games/recent"]
    .map(path => fetch("/api/ladder/" + path, { signal })));
  if (await ladderDisabled(board) || await ladderDisabled(recent)) return null;
  if (!board.ok || !recent.ok) throw new Error("ladder unavailable");
  const { bots, fit, benchmark } = await board.json();
  const { games } = await recent.json();
  return { bots, fit, benchmark, games, topPlayers: await top, live: await live };
}

/** The levels a team climbs, in order. */
export const LEVELS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];

/** The bot every other one is compared with. */
export const BENCHMARK_ID = "h_r56";
export const BENCHMARK_NAME = "House R56";
/** Fewer games than this are a record, not a percentage. */
export const FEW = 5;
const FEW_ROUNDS = 20;

const HOUSE_NOTES = new Map<string, MessageKey>([
  ["h_r56", "watch.houseR56"], ["h_standard", "watch.houseStandard"],
  ["h_heuristic", "watch.houseHeuristic"], ["h_random", "watch.houseRandom"],
]);
export const houseNote = (id: string) => HOUSE_NOTES.get(id);

export const whole = (n: number | null) => n === null ? "—" : String(Math.round(n));
const percent = (won: number, of: number) => `${Math.round(100 * won / of)}%`;
export const gamesWon = ({ wins, losses }: { wins: number; losses: number }) =>
  wins + losses >= FEW ? percent(wins, wins + losses) : null;
export const roundsWon = (won: number, of: number) => of >= FEW_ROUNDS ? percent(won, of) : "—";
/** "0.31 s", or "12 s" from ten seconds up. */
export function perMove(thinking: Thinking | null): string | null {
  if (!thinking) return null;
  const seconds = thinking.mean_ms / 1000;
  return `${seconds < 10 ? seconds.toFixed(seconds < 1 ? 2 : 1) : Math.round(seconds)} s`;
}
/** Half a rating's range, for the bots whose rating is an estimate. */
export const halfWidth = (bot: Standing) =>
  bot.pinned || !bot.ci95 ? null : whole((bot.ci95[1] - bot.ci95[0]) / 2);

export type Verdict = "above" | "close" | "below";
/** A bot is above or below House R56 only when its whole range is. */
export function verdict(ci95: [number, number], benchmark: number): Verdict {
  if (ci95[0] > benchmark) return "above";
  return ci95[1] < benchmark ? "below" : "close";
}

/** The one side a bot sat on, or undefined. */
export function sideOf(game: { seats: Seat[] }, botId: string | undefined) {
  const sides = new Set(game.seats.flatMap((seat, i) => botId && seat.bot_id === botId ? [i % 2] : []));
  return sides.size === 1 ? [...sides][0] : undefined;
}

export const isNew = (standing: Standing | null) => !standing || standing.provisional;

/** "5m ago", as server/shengji/ladder/pages.py writes it in English. */
export function ago(at: number, now: number, locale: string): string {
  const format = new Intl.RelativeTimeFormat(locale, { style: "narrow" });
  const minutes = (now - at) / 60;
  if (minutes < 60) return format.format(-Math.max(1, Math.round(minutes)), "minute");
  if (minutes < 1440) return format.format(-Math.round(minutes / 60), "hour");
  return format.format(-Math.round(minutes / 1440), "day");
}
