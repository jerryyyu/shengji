// TypeScript contract for the Sheng Ji WebSocket protocol (PROTOCOL.md v1).
// Card codes: suited = suit letter (S H D C) + rank ("S2".."SA", "H10", ...);
// jokers = "LJ" (little/black) and "BJ" (big/red).

import type { ErrorCode } from "./errorCodes";
import type { BotLevel, QueueClientMsg, QueueServerMsg } from "./queue/messages";

export interface HandCard {
  id: number;
  code: string;
}

export type Phase = "deal" | "declare" | "bury" | "play" | "round_end";

/** Ranks a game is played at, low to high. A team climbs through these, so the
 *  same list is the set of levels a room can be started at.
 *  Mirrors RANKS in server/shengji/engine/cards.py -- keep in sync. */
export const RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10",
                      "J", "Q", "K", "A"] as const;
export type Rank = (typeof RANKS)[number];

// ---------- Client -> Server ----------

export type ClientMsg =
  | { type: "ping"; nonce: number }
  | {
      type: "create_room";
      name: string;
      /** Rank both teams start at. Omit for the standard game (2). */
      start_level?: Rank;
      /** Continue this saved game of the signed-in account: the room is made
       *  with the account in its saved seat and bots in the other three, and
       *  starts at that game's last levels with its next banker. */
      resume_from?: string;
      /** The game starts at once with a bot in every empty seat, with or
       *  without this; a refused start sends an `error`, then `left`. */
      start?: boolean;
      /** On the device only: a nearby table, which waits in a lobby for
       *  people on nearby phones until its host starts it. */
      nearby?: boolean;
      /** The on-device server's table Bots (Standard when omitted); the game
       *  server sets Bots on a queue table instead. */
      bot_level?: BotLevel;
    }
  | { type: "declare"; card_ids: number[] } // anytime during deal or declare phase
  | { type: "pass_declare"; seen_call?: string } // Space-separated public cards, empty before the first call.
  | { type: "bury"; card_ids: number[] }
  | { type: "play"; card_ids: number[] }
  | { type: "next_round" }
  /** Ranked table: the player is back after the move timer marked them away. */
  | { type: "im_back" }
  /** Report another seat's player; the server answers report_received or a coded error. */
  | { type: "report_player"; seat: number; reason: ReportReason }
  /** Block (`on` true) or unblock another seat's player: the server sends
   *  this viewer none of their chat from then on, in any game, and answers
   *  with a chat_history and a state marking the seat `blocked`. */
  | { type: "block_player"; seat: number; on: boolean }
  /** Your companion's move, shared with everyone else at the table: its
   *  special, or the spot you parked it (`x`, `y` from 0 to 1 across the
   *  felt's safe area). Best effort: the server drops one too soon after the
   *  last of its kind and answers nothing. */
  | CompanionShare
  /* The table family (PROTOCOL.md "Table messages"): the same names at a
   * queue table and in a room, which the server rewrites into the message
   * that place handles. A room takes them only once its game is in play;
   * the queue's own shapes are in QueueClientMsg. */
  /** Who is sitting where at a room's or a queued table's code, without
   *  joining (room_seats; a refusal echoes the code as `peek`). */
  /** `token`: a nearby joiner's kept token for the table, so the host's
   *  answer names the seat it holds (RoomSeats.held_seat); nearby only. */
  | { type: "table_peek"; code: string; token?: string }
  /** Leave the table: a room's seat (the server replies {type:"left"}), a
   *  pending invite Join, or the queue. */
  | { type: "table_leave" }
  | QueueClientMsg;

export type ReportReason = "abuse" | "spam" | "cheating" | "other";

// ---------- Server -> Client ----------

export interface ErrorMsg {
  type: "error";
  message: string;
  /** Machine-readable case. Typed so a new server code cannot be handled by
   *  a stale client branch that silently falls through to a generic toast. */
  code?: ErrorCode;
  /** Set on a refused table_peek only: the code it was asked about. */
  peek?: string;
  /** A queue cooldown's end (Unix seconds, server clock), on code "cooldown". */
  cooldown_until?: number;
}

export interface RoomPlayer {
  seat: number;
  name: string;
  is_bot: boolean;
  connected: boolean;
  /** A person's companion, `"<companion>/<colour>"`; null for a bot, absent from older servers. */
  look?: string | null;
  /** The board whose ring their picture wears (`StatePlayer.ring`). */
  ring?: string;
}

/** The room you sit in, sent once as its game starts (a room has no lobby),
 *  ahead of the game's first `state`. */
export interface RoomMsg {
  type: "room";
  room: string;
  you: number;
  host: number;
  players: RoomPlayer[];
  /** Rank both teams start at, fixed when the room was created. */
  start_level: Rank;
  /** Built by the matchmaking queue: a rated game between strangers.
   *  Absent offline. */
  matched?: boolean;
  /** The opener: the same seat as `host`, which holds the table's opener
   *  controls in play. */
  opener?: number;
  /** Whether newcomers may be offered a bot seat once the game is in play
   *  (on at creation). */
  allow_joiners?: boolean;
  /** The table's Bots, fixed for the game (a ranked room is always
   *  "advanced"). Absent offline. */
  bot_level?: BotLevel;
  /** A nearby table's lobby, hosted on a phone (offline/server/nearby):
   *  whose Ready is in (a signal only), the seconds until bots take the open seats (null
   *  while the host is alone), and whether someone has joined. */
  nearby?: { ready?: number[]; bots_in: number | null; locked: boolean };
}

export interface StatePlayer {
  seat: number;
  name: string;
  is_bot: boolean;
  /** A person's companion, `"<companion>/<colour>"`; null for a bot, absent from older servers. */
  look?: string | null;
  /** The board whose ring their picture wears; absent for none, from older
   *  servers, and to a viewer who is not shown the boards. */
  ring?: string;
  /** Where its person parked the companion (a `companion` home), from 0 to 1 across the felt's safe area; absent when never parked. */
  home?: [number, number];
  connected: boolean;
  team: 0 | 1; // seat % 2
  cards_left: number;
  is_banker: boolean;
  /** Seconds until a bot covers this disconnected human; null otherwise.
   *  Tick it down locally — broadcasts are event-driven, not per-second. */
  takeover_in: number | null;
  /** "human" | "bot" | "bot_cover" — explicit, not inferred from is_bot. */
  controller: Controller;
  /** Name of the absent owner while a bot covers their seat. */
  reserved_for: string | null;
  /** Seconds this seat stays exclusively its owner's after a drop; null once
   *  the window has passed and anyone may claim it. Same deadline as
   *  takeover_in, so the two can never disagree. */
  reserved_secs: number | null;
  /** Move timer (ranked tables): seconds this seat has left for the decision
   *  it owes (a play, a bury or the round-end Next); null when no clock runs
   *  for it, as at every table without the move timer. Tick it down locally,
   *  like takeover_in. Absent offline (offline/fixtures/online_only.json). */
  turn_deadline?: number | null;
  /** The move timer ran out too often: the bot is playing every decision for
   *  this present player until they are back. Absent offline. */
  away?: boolean;
  /** The owner pressed Leave: a bot plays the seat at once, and the table
   *  names it "Bot (Alice left)". Absent offline. */
  left?: boolean;
  /** This viewer blocked the seat's player (block_player): the server sends
   *  none of their chat. Present only when true, so never offline, where
   *  every other seat is a bot. */
  blocked?: boolean;
}

export interface Trump {
  suit: string | null; // "S" | "H" | "D" | "C" | "NT"
  rank: string;
  declarer: number | null;
}

/** What a play IS, as decided by the engine. The client cannot compute this:
 *  whether pairs form a tractor depends on consecutiveness under the trump
 *  ordering, where trump-rank cards and jokers sit outside their printed
 *  ranks. */
export type PlayShape = "single" | "pair" | "tractor" | "throw";

export interface TrickPlay {
  seat: number;
  cards: string[]; // codes only for other players
  shape?: PlayShape;
}

export interface Trick {
  leader: number;
  plays: TrickPlay[];
}

export interface LastTrick extends Trick {
  winner: number;
  points: number;
}

export interface Declaration {
  seat: number;
  cards: string[];
}

export interface RoundResult {
  attacker_points: number;
  kitty_points: number;
  kitty_cards: string[];
  winner_team: 0 | 1;
  level_change: number;
  next_banker: number;
  new_levels: [string, string];
  /** Each team's level the round was played at (before the climb, and on a
   *  won game before the restart); absent from an older server. */
  old_levels?: [string, string];
  games_won: [number, number];
  /** True on the round that took a team past A. */
  point_scored: boolean;
  game_over: boolean;
  /** The receiving seat's own rating after this round; present only for a
   *  signed-in player, and only once the server has stored the round. */
  rating?: RoundRating;
  /** This seat was taken mid-round from an open table: not ranked for it. */
  unranked?: "joined" | "guest";
}

/** The table's corner line about an open-table newcomer: "trick", they take
 *  the seat after this trick; "round", they were seated at this round end and
 *  play from the next round. */
export interface JoinNotice {
  seat: number;
  name: string;
  when: "trick" | "round";
}

export interface RoundRating {
  rating: number;
  /** This round's change, rounded to a whole point. */
  delta: number;
  /** The change over the whole game, on the round that wins a game. */
  game_delta?: number;
}

/** The players' view of their watchers: how many watch now, the latest
 *  "is watching" toast (`told` bumps once per toast; `joined` is who it
 *  tells of, a leaderboard-listed watcher by name and look, anyone else null), and the
 *  listed watchers' names now (at most two). */
export interface Watchers {
  count: number;
  told: number;
  joined: ({ name: string; look?: string } | null)[];
  named: string[];
}

export interface GameState {
  type: "state";
  room: string;
  you: number;
  /** Built by the matchmaking queue: a rated game between strangers.
   *  Absent offline. */
  matched?: boolean;
  /** This viewer sits as a guest: their rounds are not ranked. Absent
   *  offline. */
  guest?: boolean;
  /** The seat holding the table's opener controls: only it switches Allow
   *  joiners. Passes to the next person round the table when it leaves. */
  opener?: number;
  /** Tables that take joiners, ranked or casual: whether newcomers may be
   *  offered a bot seat. */
  allow_joiners?: boolean;
  /** Tables that take joiners: newcomers taking a seat (see JoinNotice). */
  joining?: JoinNotice[];
  /** Sent only to a newcomer waiting for its handover: `you` is the seat it
   *  takes, which the bot plays until the trick ends. */
  joining_you?: boolean;
  /** This seat was taken mid-round from a ranked open table and that round
   *  is in play: it is not ranked for this viewer, and leaving it costs the
   *  join wait. Always sent by the server; absent offline. */
  joined_round?: boolean;
  /** Who held this seat before this viewer took it mid-round, at any table;
   *  sent only while that round is in play. */
  took_seat?: { name: string; is_bot: boolean };
  /** Who watches this table one round behind (PROTOCOL.md "Watching a
   *  table"). Absent offline. */
  watchers?: Watchers;
  phase: Phase;
  ready?: number[];   // seats that confirmed the round end
  players: StatePlayer[];
  hand: HandCard[];
  levels: [string, string];
  /** Games won by each team. A team wins one by holding A; the levels
   *  then restart and play continues. NOT card points. */
  games_won: [number, number];
  banker: number | null;
  trump: Trump | null;
  turn: number | null; // whose action is awaited (bury/play); null during deal/declare
  // deal & declare phases (declaration is a race, not a rotation)
  declare_options: number[][]; // your valid declarations right now; [] if you can't beat the current one
  current_declaration: Declaration | null;
  passed: number[]; // seats done with the declare window (cleared when someone declares)
  /** Seconds left in the post-deal declare window; null outside it. Tick it
   *  down locally, like turn_deadline. */
  declare_deadline?: number | null;
  // play phase
  trick: Trick | null;
  last_trick: LastTrick | null;
  /** Tricks resolved this round; absent from an older server or host. */
  tricks_done?: number;
  attacker_points: number;
  kitty_count: number;
  // round_end
  round_result: RoundResult | null;
  message: string | null;
  /** A notice outlives `message`, which the very next play clears. Today the
   *  only kind is a refused throw: the player needs to see WHAT they threw,
   *  and with bots the clearing play lands about 0.7 s later. The client may
   *  dismiss it early; that is per-viewer and never told to the server. */
  notice: Notice | null;
}

export interface Notice {
  /** Bumps per notice, so a dismissal applies to one notice, not the slot. */
  id: number;
  kind: "failed_throw";
  seat: number;
  /** What the player tried to throw. */
  attempted: string[];
  /** What the engine forced instead. Never the card that beat it: that is
   *  hidden information the thrower has not earned by throwing. */
  forced: string[];
}

export interface EventMsg {
  type: "event";
  kind: string;
  [key: string]: unknown;
}

/** Confirmation of leave_room; the connection may create/join rooms again. */
export interface LeftMsg {
  type: "left";
  /** Why the server sent this without a leave_room: the host removed this
   *  player; the away owner came back before a newcomer's handover
   *  (reclaimed); the game ended first (table_closed); or this away
   *  player's seat went to a newcomer (seat_given). */
  reason?: "removed" | "reclaimed" | "table_closed" | "seat_given" | "partner_left" | "host_left";
  message?: string;
}

export type ServerMsg =
  /** `build`: the page build the server serves now (reloadGate.ts).
   *  `collection`: whether this socket's account is shown the Collection now
   *  (serverCollection.ts). */
  | { type: "heartbeat_ready"; build?: string; collection?: boolean }
  | { type: "pong"; nonce: number }
  | ErrorMsg
  | RoomMsg
  | GameState
  | EventMsg
  | LeftMsg
  | RoomSeats
  | TableSeats
  | ChatMsg
  | ChatHistory
  | ResumeMsg
  | ReportReceivedMsg
  | CompanionMsg
  | QueueServerMsg;

/** What a companion move a person shares carries (`ClientMsg`). */
export type CompanionShare = { type: "companion"; act: "special" } | { type: "companion"; act: "home"; x: number; y: number };

/** Another seat's person shared its companion's move: `seat` plays its
 *  special, or walks to and stays at (`x`, `y`) of the felt's safe area. */
export type CompanionMsg = { type: "companion"; seat: number; act: "special" } | { type: "companion"; seat: number; act: "home"; x: number; y: number };

/** The server stored this viewer's report; ``message`` is shown as a toast. */
export interface ReportReceivedMsg {
  type: "report_received";
  seat: number;
  message: string;
}

/** Every coded error the server can send: the keys of `ERROR_ROUTES`. */
export type { ErrorCode } from "./errorCodes";

/** "human" — a connected person; "bot" — a permanent bot seat;
 *  "bot_cover" — a bot covering someone who dropped. Never infer from is_bot. */
export type Controller = "human" | "bot" | "bot_cover";

export interface ChatHistory {
  type: "chat_history";
  room: string;
  through_id: number;
  messages: ChatMsg[];
}

export type SystemEventKind = "joined" | "left" | "disconnected" | "reconnected" | "reconnected_from_bot"
  | "bot_playing_for" | "took_seat" | "took_over";

export interface ChatMsg {
  type: "chat";
  id: number;
  room: string;
  /** -1 marks a system line; null a line from someone no longer at the table. */
  seat: number | null;
  name: string;
  text: string;
  /** A quick phrase's id (quickPhrases.ts): a client that knows it words the
   *  line in its own language; `text` is the sender's wording. */
  phrase?: string;
  /** A system line's kind and participants (server.py system_event); a
   *  client words the line from these, never from `text`. `actor` is always
   *  a person. Absent from older servers, whose `text` is shown as sent. */
  event?: SystemEventKind;
  actor?: string;
  /** A seat claim's previous holder: `actor` took `target`'s seat
   *  ("took_seat") or took over for a dropped `target` ("took_over"). */
  target?: string;
  /** Whether `target` was a bot. */
  target_is_bot?: boolean;
  t: number;
}

export interface ResumeMsg {
  type: "resume";
  token: string;
  gen: number;
}

export interface RoomSeats {
  type: "room_seats";
  room: string;
  table?: undefined;
  in_game: boolean;
  seats: {
    seat: number; name: string; is_bot: boolean; connected: boolean;
    team: number;
    /** Bot seat, OR a human who has dropped (a bot is covering it). */
    claimable: boolean;
    controller: Controller;
    reserved_secs: number | null;
    /** The seat this device left by choice at a casual table: Join takes it back. */
    yours?: true;
  }[];
  /** A ranked table: `claimable` marks the seats its invite may take (bot
   *  seats, away seats from a round boundary); signed-in players only. */
  ranked?: boolean;
  /** A ranked table with no seat to take. */
  full?: boolean;
  /** A nearby table's answer to a peek that carried a kept token: the seat
   *  that token resumes, or null when the table does not know it. Absent
   *  from an older host, and from a peek with no token. */
  held_seat?: number | null;
}

/** The peek's answer for a queued table's code (PROTOCOL.md "room_seats"):
 *  all four seats, names only, before any game. */
export interface TableSeats {
  type: "room_seats";
  room: string;
  table: true;
  mode: "ranked" | "casual";
  in_game: false;
  allow_joiners: boolean;
  /** A code join by one person meets table_full. */
  full: boolean;
  /** The host's Join is in flight: a code join meets table_closed. */
  closed: boolean;
  /** `you`: the asker's own seat; its own table's code opens no Join. */
  seats: { seat: number; team: number; state: "taken" | "open" | "held"; name: string | null; ready: boolean;
           you?: true }[];
}
