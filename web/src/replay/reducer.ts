// Rebuild one round, as its viewer saw it, from the filtered room-log events
// that `GET /api/me/games/{id}/rounds/{n}` returns. Pure: no socket, no fetch.
// The records carry the room log's own keys (server.py `log_event`):
//   round_start {deck, banker, trump_rank, levels, players[{seat,name,is_bot}]}
//   declare {seat, cards}   trump {suit ("NT" or a letter), rank, banker, declared}
//   bury {seat, cards}      play {seat, cards}   trick {winner, points, plays}
//   round_end {attacker_points, kitty, kitty_points, winner_team, level_change,
//              new_levels, next_banker, game_over, games_won, point_scored}
// Hidden cards are tolerated in every form the filter might use: a deck
// position that is null (or "?"), a missing `deck` with a `hand` list for the
// viewer instead, a bury without cards. Unknown cards are never invented: a
// seat whose hand is unknown keeps only a card count.
import type { HandCard, Trick } from "../protocol";
import { compareCards } from "./cards";

const HAND_SIZE = 25;
const DEALT = 4 * HAND_SIZE;
const KITTY = 8;

export interface RoundEvent {
  e: string;
  [key: string]: unknown;
}

export interface RoundReplayDoc {
  game_id: string;
  round: number;
  seat: number;
  players: string[];
  finished: boolean;
  events: RoundEvent[];
}

export interface RoundEndRecord {
  attacker_points: number;
  kitty?: string[] | null;
  kitty_points: number;
  winner_team: 0 | 1;
  level_change: number;
  new_levels: [string, string];
  next_banker: number;
  game_over: boolean;
  games_won: [number, number];
  point_scored: boolean;
}

export interface ReplayPlayer {
  seat: number;
  name: string;
  is_bot: boolean;
  /** The seat's companion look as the round began (the watch feed only; a
   *  bot has none). */
  look?: string | null;
}

export interface ReplaySetup {
  seat: number;
  players: ReplayPlayer[];
  trumpRank: string;
  /** "NT", a suit letter, or null when the log has no trump record. */
  trumpSuit: string | null;
  banker: number | null;
  trumpDeclared: boolean;
  declarations: { seat: number; cards: string[] }[];
  levels: [string, string];
  /** The viewer's own bury, when the viewer was the banker. */
  ownBury: string[] | null;
  /** The kitty as dealt, when the viewer may see it. */
  kitty: string[] | null;
  finished: boolean;
}

export type FrameKind = "deal" | "start" | "play" | "end";

export interface ReplayFrame {
  kind: FrameKind;
  /** 1-based trick number; 0 before the first play. */
  trickNo: number;
  /** Index into the trick's plays for a "play" frame; -1 otherwise. */
  playNo: number;
  trick: Trick | null;
  /** Set once the trick is complete. */
  winner: number | null;
  trickPoints: number | null;
  /** The viewer's hand at this step. */
  hand: HandCard[];
  /** Every seat's hand where it is known (the viewer's always; others only
   *  in a finished round), else null. */
  hands: (HandCard[] | null)[];
  cardsLeft: number[];
  attackerPoints: number;
  /** Whose play comes next; null between tricks' resolution and at the end. */
  turn: number | null;
  result: RoundEndRecord | null;
}

export interface Replay {
  setup: ReplaySetup;
  frames: ReplayFrame[];
  /** Number of tricks with at least one play. */
  trickCount: number;
  /** Whether the log reached round_end. */
  complete: boolean;
}

function cardList(v: unknown): string[] | null {
  return Array.isArray(v) && v.every(known) ? v : null;
}

function known(code: unknown): code is string {
  return typeof code === "string" && code !== "?" && code !== "";
}

type Hands = (HandCard[] | null)[];

/** `hand` without `cards`. A card the viewer never saw (a kitty card hidden by
 *  the filter) is not in the hand; it is skipped, and no other card goes for it. */
function removeCards(hand: HandCard[], cards: string[]): HandCard[] {
  const next = [...hand];
  for (const code of cards) {
    const at = next.map((c) => c.code).lastIndexOf(code);
    if (at >= 0) next.splice(at, 1);
  }
  return next;
}

/** The cards deck position `i` deals to seat `i % 4`, their ids the positions so
 *  they stay stable as the hand shrinks. Another seat's hand is shown only when
 *  every card of it is known; the viewer's own partial hand still beats none. */
function dealtHand(deck: unknown[], seat: number, own: boolean): HandCard[] | null {
  const dealt = deck.slice(0, DEALT).map((code, id) => ({ id, code })).filter((c) => c.id % 4 === seat);
  const seen = dealt.filter((c): c is HandCard => known(c.code));
  return seen.length > 0 && (own || seen.length === dealt.length) ? seen : null;
}

function asPlayers(v: unknown, names: string[]): ReplayPlayer[] {
  const list = Array.isArray(v) ? (v as Partial<ReplayPlayer>[]) : [];
  return [0, 1, 2, 3].map((seat) => {
    const p = list.find((x) => x && x.seat === seat);
    return {
      seat,
      name: (p?.name as string | undefined) ?? names[seat] ?? `Seat ${seat + 1}`,
      is_bot: Boolean(p?.is_bot),
      ...(typeof p?.look === "string" ? { look: p.look } : {}),
    };
  });
}

const ABSENT: RoundEvent = { e: "absent" };

export function buildReplay(doc: RoundReplayDoc): Replay {
  const { events, seat } = doc;
  const first = (kind: string): RoundEvent => events.find((e) => e.e === kind) ?? ABSENT;
  const rs = first("round_start");
  const tr = first("trump");
  const end = first("round_end");
  const complete = end !== ABSENT;

  const trumpRank = String(tr.rank ?? rs.trump_rank ?? "2");
  const trumpSuit = typeof tr.suit === "string" ? tr.suit : null;
  const banker = [tr.banker, rs.banker].find((b) => typeof b === "number") ?? null;
  const order = (a: HandCard, b: HandCard) => compareCards(a.code, b.code, trumpSuit, trumpRank);
  const declarations = events.filter((e) => e.e === "declare")
    .map((e) => ({ seat: Number(e.seat), cards: cardList(e.cards) ?? [] }));
  const levels: unknown[] = Array.isArray(rs.levels) ? rs.levels : ["2", "2"];
  const buried = cardList(first("bury").cards);

  const deck: unknown[] = Array.isArray(rs.deck) ? rs.deck : [];
  const kitty = (deck.length >= DEALT + KITTY ? cardList(deck.slice(DEALT, DEALT + KITTY)) : null) ?? cardList(rs.kitty);
  const hands: Hands = [0, 1, 2, 3].map((s) => dealtHand(deck, s, s === seat));
  hands[seat] ??= cardList(rs.hand)?.map((code, i) => ({ id: 1000 + i, code })) ?? null;

  const frames: ReplayFrame[] = [];
  const cardsLeft = [HAND_SIZE, HAND_SIZE, HAND_SIZE, HAND_SIZE];
  let attackerPoints = 0;
  const push = (frame: Pick<ReplayFrame, "kind"> & Partial<ReplayFrame>): void => {
    const sorted = hands.map((h) => h && [...h].sort(order));
    frames.push({
      trickNo: 0, playNo: -1, trick: null, winner: null, trickPoints: null, attackerPoints, turn: null, result: null,
      ...frame, hands: sorted, hand: sorted[seat] ?? [], cardsLeft: [...cardsLeft],
    });
  };

  push({ kind: "deal" });
  // The banker picks up the kitty and buries eight; with no bury to see, only
  // the viewer's own kept cards are known.
  if (banker !== null) {
    const held = hands[banker];
    const picked = held && [...held, ...(kitty ?? []).map((code, i) => ({ id: DEALT + i, code }))];
    if (picked && buried) hands[banker] = removeCards(picked, buried);
    else hands[banker] = banker === seat ? picked : null;
  }
  push({ kind: "start", turn: banker });

  let trick: Trick | null = null;
  let open = false;
  let trickNo = 0;
  for (const ev of events) {
    const last = frames[frames.length - 1];
    if (ev.e === "play") {
      const s = Number(ev.seat);
      const cards = cardList(ev.cards) ?? [];
      if (!open) trickNo += 1;
      const before: Trick = open && trick ? trick : { leader: s, plays: [] };
      trick = { ...before, plays: [...before.plays, { seat: s, cards }] };
      open = true;
      const hand = hands[s];
      if (hand) hands[s] = removeCards(hand, cards);
      cardsLeft[s] = Math.max(0, cardsLeft[s] - cards.length);
      push({ kind: "play", trickNo, playNo: before.plays.length, trick, turn: trick.plays.length < 4 ? (s + 1) % 4 : null });
    } else if (ev.e === "trick" && open) {
      open = false;
      const winner = Number(ev.winner);
      const trickPoints = Number(ev.points) || 0;
      if (banker !== null && winner % 2 !== banker % 2) attackerPoints += trickPoints;
      frames[frames.length - 1] = { ...last, winner, trickPoints, attackerPoints, turn: winner };
    } else if (ev.e === "round_end") {
      const result = ev as unknown as RoundEndRecord;
      push({ kind: "end", trickNo, trick, winner: last.winner, trickPoints: last.trickPoints, result,
             attackerPoints: Number(result.attacker_points) || attackerPoints });
    }
  }

  return {
    setup: {
      seat,
      players: asPlayers(rs.players, doc.players),
      trumpRank,
      trumpSuit,
      banker,
      trumpDeclared: Boolean(tr.declared ?? declarations.length > 0),
      declarations,
      levels: [String(levels[0]), String(levels[1])],
      ownBury: banker === seat ? buried : null,
      kitty: kitty ?? cardList(end.kitty),
      finished: doc.finished && complete,
    },
    frames,
    trickCount: trickNo,
    complete,
  };
}

/** First frame of trick `n` (1-based), or the last frame when out of range. */
export function frameOfTrick(replay: Replay, n: number): number {
  const i = replay.frames.findIndex((f) => f.kind === "play" && f.trickNo === n && f.playNo === 0);
  return i >= 0 ? i : replay.frames.length - 1;
}

/** Step to the previous / next trick boundary: back goes to the start of the
 *  current trick (or of the previous one if already there); forward goes to
 *  the last play of the current trick (or of the next one if already there). */
export function stepTrick(replay: Replay, at: number, dir: -1 | 1): number {
  const frames = replay.frames;
  const last = frames.length - 1;
  if (dir === 1) {
    for (let i = at + 1; i <= last; i++) {
      const f = frames[i];
      const next = frames[i + 1];
      if (f.kind === "end") return i;
      if (f.kind === "play" && (!next || next.kind !== "play" || next.trickNo !== f.trickNo)) return i;
    }
    return last;
  }
  for (let i = at - 1; i >= 0; i--) {
    const f = frames[i];
    if (f.kind === "start" || (f.kind === "play" && f.playNo === 0)) return i;
  }
  return 0;
}
