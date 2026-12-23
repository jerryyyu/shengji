# Sheng Ji WebSocket Protocol (v1)

Single WebSocket endpoint: `ws://localhost:8000/ws`. All messages are JSON objects with a `type` field. The handshake may carry the optional `sj_session` cookie (docs/accounts.md): the server then remembers the account on the seat and, when `name` is empty, uses the account's first name; the wire protocol itself is unchanged. The server is authoritative: after any change it broadcasts a full personalized `state` to every player. The client renders state; it never computes rules.

## Card codes

A card is a string code:

- Suited: suit letter + rank symbol. Suits `S H D C`. Ranks `2 3 4 5 6 7 8 9 10 J Q K A`. Examples: `"S2"`, `"H10"`, `"DA"`, `"CJ"` (club jack).
- Jokers: `"LJ"` = little/black joker, `"BJ"` = big/red joker.

Two decks are used, so each code appears twice. Every physical card instance has a numeric `id` (0–107) unique within the round. Hands are lists of `{id, code}`. When the client acts on cards it sends **ids**; when the server describes other players' plays it sends **codes** only.

## Client → Server

| type | fields | when |
|------|--------|------|
| `create_room` | `name` (player display name), optional `start_level` (rank both teams start at: `"2"`..`"10"`, `"J"`, `"Q"`, `"K"`, `"A"`; omit for `"2"`), optional `bot_level` (`"beginner"`, `"standard"` or `"advanced"`, the bots in the other seats; omit (or `null`) for `"advanced"`, the served bot; any other value is `bad_setting`; a `resume_from` game keeps `"advanced"`), optional `start: true`. The game starts at once with a bot in every empty seat, with `start` or without it (the client sends it; a create without it is counted as an out-of-date page's, see "Table messages"): one `room` frame, then the game's frames. A refused start discards the room: the creator gets the `error`, then `left` | anytime before joining |
| `table_allow_joiners` | `on: boolean` | the opener of an ordinary room in play, ranked or casual: whether the queue may offer its bot seats to newcomers (see "Open tables"). On at creation; refused in a test room |
| `table_join` | `code` (4-letter code), `name`, optional `seat`, optional `token` (from `resume`), optional `expect: "room"` | from the lobby, to a room in play: claim a bot's or a dropped human's seat, or resume your own by `token`; a queued table's code sits at that table (see "Table messages"). A code that names neither answers `room_not_found` with `expect: "room"`, else `table_not_found` |
| `table_peek` | `code` | from the lobby (not from a seat), WITHOUT joining — answered with `room_seats`, for a live room's code or a queued table's (see "Table codes"). A live room's code is not limited. Any other code is limited to 30 per account (a guest: per socket) per minute; past it the answer is `error` with code `room_not_found` and `peek` (the asked code), the refusal every client's peek already settles on |
| `table_chat` | `text` (<=300 chars) | seated in a game: the line goes to the table and the room log |
| `declare` | `card_ids: number[]` (1 or 2 ids of a valid declaration) | anytime during `deal` or `declare` phase |
| `pass_declare` | — | `declare` phase (marks you done with the declare window) |
| `bury` | `card_ids: number[]` (exactly 8) | you are banker, phase `bury` |
| `play` | `card_ids: number[]` | your play turn |
| `next_round` | — | phase `round_end`; EVERY connected human must send it before the round advances |
| `table_leave` | — | anytime after joining; server replies `{type:"left"}` |
| `companion` | `act: "special"`, or `act: "home"` with `x`, `y` (numbers from 0 to 1: the point across the felt's safe area, left to right, and down the felt, top to bottom) | seated in a game, a person whose seat draws a companion: shares a tap on your companion (its special) or the spot a tap on the felt parked it with everyone else at the table. Best effort: one sooner than 5 s (a special) or 1 s (a home) after the seat's last of its kind, from a bot's or a stale socket, a seat its person left, or with a bad point is dropped, and nothing is answered. The device's own tables (offline, Nearby) do not relay it |

Invalid actions get an `error` message; state is unchanged.

## Server → Client

### `{type: "error", message: string, code?: string}`

Codes: `room_not_found`, `room_full` (every seat held by a CONNECTED human),
`choose_seat` (seats exist but each belongs to a dropped player — the client
should re-peek and offer the picker rather than auto-taking one),
`seat_unavailable` (the seat was claimed
between a peek and the join — the client should re-peek rather than accept a
different seat, since a different seat means a different TEAM).
`rate_limited` (a client address past its limits: room creates, live rooms it
opened, code lookups or queue starts) and `server_busy` (the server holds its
most rooms, created and queued together; a `create_room` is refused until
some close, and a queue start, by Play with bots or a due waiting table, stays
in the queue with its table and seats, and starts once one closes; a due start
tells each person once).

Per [client address](docs/accounts.md) the limits are 40 open sockets (past it the
handshake is refused with close code 1013), 12 live rooms it created and 30
creates per 10 minutes, 120 code lookups (`table_peek`, `table_join` to a room)
per minute and 30 lookups of codes that name nothing per 10 minutes (then
lookups are refused: a peek with `room_not_found` and `peek`, a join with
`rate_limited`), and 60 queue starts per 10 minutes. The server holds at most
300 rooms and 3000 sockets. A WebSocket message over 64 KiB closes the socket.
Each number is an environment setting (`SHENGJI_*`, `server/shengji/api/limits.py`).
`code` is set for machine-readable cases: `"room_not_found"` (the room no
longer exists — the client should clear its saved room and return to the
lobby instead of retrying), `"no_room"` (a room action from a socket that holds
no seat: a page still showing a table asks for its saved seat back once, else
returns to the lobby), `"retired"` (a retired message name, listed in
"Table messages": the page is out of date), and `"bad_start_level"` (`create_room` carried a
`start_level` that is not a known rank). An unknown `start_level` is REFUSED,
never coerced to `"2"`: silently downgrading it would hand the player a game
their own lobby misdescribes. No room is created, and the socket stays usable.
The full list of codes, and who says each one to the player, is
`ERROR_ROUTES` in `web/src/errorCodes.ts`; a server test fails when a code the
server sends has no row there, or a row names a code no server sends.

### `{type: "room", room: string, you: number, host: number, opener: number, start_level: string, players: RoomPlayer[], allow_joiners?: boolean, bot_level?: "beginner" | "standard" | "advanced"}`
Sent once by `create_room`, before its game starts: the frame the client saves the room from. `RoomPlayer = {seat: number, name: string, is_bot: boolean, connected: boolean}`. Seats 0–3. Teams: seats 0+2 vs 1+3.

### Created rooms

A room exists only to play its game: `create_room` starts it at once, and
nobody sits at a room before its game. `opener` is the same seat as `host`:
the creator, and when the opener leaves the game, the next person round the
table. In a room, the messages that set a table up before its game
(`table_move`, `table_start`, `table_start_now`, `table_start_bots`,
`table_start_level`, `table_bot_level`) are refused with "Game already started.".
Allow joiners (`table_allow_joiners`; every ordinary room; on at creation) says
whether the queue may offer the room's bot seats.

`start_level` is the rank BOTH teams begin at: set at `create_room` and
echoed to everyone so a joiner knows what game they are taking a seat in. A team wins a game by
successfully DEFENDING at `A`, so a higher start level is simply a shorter game.
The room then plays on (see `games_won` below).

### Ranked rooms

Only a ranked room's rounds are rated, and only the ranked queue makes one
(`matched: true`). A room from the casual queue is an ordinary unranked room,
with no move timer, and so is every room made with `create_room` (Play bots,
a test room and a continued saved game included). A ranked room starts at
level `"2"`, fixed, so every rated game is the same game: `table_start_level` is
refused there. Its signed-in seats are rated from the round-start snapshot;
a guest seat counts 800 (a new account's start) and is never rated itself, and a bot seat counts its level's anchor (Advanced 1059, Standard and Beginner 1000). A
person who claims a seat mid-round is rated from the next round. An unranked room is never rated: its `round_result` carries no
`rating`, and the client shows no rating line.

### Trick plays carry a `shape`

Each play in `trick` / `last_trick` includes `shape`: `"single" | "pair" |
`"tractor" | "throw"`, decided by the ENGINE. Clients must not infer it —
whether pairs form a tractor depends on consecutiveness under the trump
ordering, where trump-rank cards and jokers sit outside their printed ranks.
The voice announcer inferred it and called a two-pair 甩牌 a 拖拉机.

### `{type: "room_seats", room, in_game: bool, seats: [{seat, name, is_bot, connected, team, claimable, reserved_secs, controller}]}`

Reply to `table_peek`. Read-only: it does not seat the asker and reveals no
private information. The lobby uses it to show a seat picker when a game is in
progress and more than one bot seat is open — which bot you replace decides
who your partner is. A seat its owner left by choice is the bot's: it reads as
a bot seat under the bot's name (`is_bot: true`, `controller: "bot"`), never
the leaver's. At a casual table it is `claimable` and marked `yours: true` for
the device or account that left it, whose Join takes that seat back (the Join
panel glows it); a ranked table offers no leaver its seat. For anyone else it
is claimable as a dropped seat is.

A queued table's code is answered with the table form instead; a room wins a
code both could hold, and a code that names neither is
`room_not_found` with `peek` set to the asked code, normalised, so a client
matches a refusal to its peek by code as it matches `room_seats` by `room`
(an older client reads the field as nothing):

`{type: "room_seats", room, table: true, mode, in_game: false, allow_joiners, full, closed, seats: [{seat, team, state, name, ready}]}`

- `seats`: all four, in seat order. `state` is `"taken"`, `"open"` or
  `"held"` (a Duo opener's partner seat). A taken seat's `name` is the name
  the table shows and `ready` whether that person's Start is in; an open or
  held seat has `name: null`, `ready: false`. A lone entry's seats are where
  its game would put it: one person at seat 0, a pair (or a Duo opener and
  its held seat) at 0 and 2. The asker's own seat carries `you: true`: its
  own table's code changes nothing, so the client opens no Join panel.
- `mode`: `"ranked"` or `"casual"`, the mode a code join sits in.
- `full`: a code join by one person meets `table_full`. The first single by
  a Duo opener's code takes the held seat, so that code is not full.
- `closed`: a Join of the table's host is in flight, and a code join meets
  `table_closed`.
- `allow_joiners`: the opener's switch. Off, Play seats no stranger there;
  a code join still sits (see "Table codes").

Anyone holding the code may peek, signed in or not. The frame carries
names only: no account id, rating or sitting token. A table that has
started is a room, and its code answers with the room form.

### `{type: "chat_history", room, through_id, messages[]}`

One authoritative snapshot per attach, sent **before** the first state. The
client REPLACES that room's log with it — never merges — so a reconnect cannot
double the log.

### `{type: "chat", room, id, seat, name, text, t}`

`seat: -1` marks a SYSTEM line (joins, leaves, seat claims, bot takeover and
handback). `id` is monotonic **per room**, so a client drops any id already in
its snapshot. Ids restart per room; always key the log by `room`.

### `{type: "companion", seat, act: "special" | "home", x?, y?}`

Another seat's person shared its companion's move (`companion` above): to every
other connected person at the table and to a Join waiting for its handover,
never to its sender. `seat` plays its special, or walks to the point (`x`, `y`)
of the receiver's own felt and stays there for the table. A parked spot is also
carried in every `state` frame as that seat's `players[].home: [x, y]`, so a
rejoin or a late arrival draws it there; a new holder of the seat starts with
none. Watchers (finished-round replays over HTTP) receive neither. A viewer
not shown companions at the table draws nothing.

### `{type: "resume", token, gen}`

Sent on every attach. `token` is the seat's opaque identity — names are NOT
identity, and the token is what lets a player resume their own seat even while
a stale socket of theirs is still open. Store it and send it back in
`table_join`. `gen` is the connection generation that now owns the seat.

### `{type: "heartbeat_ready", build?: string, collection?: boolean}`

Sent first on a socket opened with `?heartbeat=1` (after only a suspended
account's `account_suspended` error): the socket may now send
`{type: "ping", nonce}`, answered with `{type: "pong", nonce}`. The page holds
one ping in flight and replaces the socket when its pong misses the deadline:
away from a table it pings 15 s after the last pong (15 s deadline), at a
table 8 s after it (6 s deadline), when a table action has had no message at
all back for 1.5 s (3 s deadline), and on coming back into view or onto a
network (2 s deadline). The server answers a ping at once, from the socket's
own receive loop (`web/src/ws.ts`). The server's own WebSocket keepalive
pings every 10 s and closes a socket whose pong is 10 s late. `build` is the
build id of the page the server serves (the `shengji-build` meta tag of its
index.html, read at startup; absent when it has none), also shown as
`web_build` in `/healthz`. A page of another build reloads itself at the next
moment that drops no seat: off every table and queue (never at a round's end,
where a closed socket leaves the ready quorum), with no sheet open and no text field focused or holding a
draft; never offline, and at most once per build per tab (`web/src/reloadGate.ts`).
`collection` is whether the socket's account (a guest on a cookieless socket)
is shown the Collection and the table companions now: `COLLECTION_ENABLED`,
or the account in `COLLECTION_ACCOUNTS`. It overrides what the page read from
`/api/auth/config` and `/api/me` at load, so a secret change (which restarts
the machine, and so reconnects every page) turns companions and the
Collection tab off or on in every open page without a reload. A page ignores
it offline and in a Nearby game, and a server that omits it changes nothing
(`web/src/serverCollection.ts`).

### `{type: "state", ...GameState}`
Full personalized game state:

```ts
interface GameState {
  type: "state";
  room: string;
  you: number;                    // your seat
  phase: "deal" | "declare" | "bury" | "play" | "round_end" | "game_over";
  players: {
    seat: number; name: string; is_bot: boolean; connected: boolean;
    team: 0 | 1;                  // seat % 2
    ring?: string;                // the board whose ring the person's picture wears ("parlour",
                                  // "newyear", "market", "koi"). Sent only to a viewer the boards'
                                  // switch covers; absent for none, a bot and a seat left by choice.
                                  // Nothing else of a board is ever sent to the table
    cards_left: number;
    is_banker: boolean;
    controller: "human" | "bot" | "bot_cover";  // bot_cover = a bot covering a dropped human
    takeover_in: number | null;   // seconds before the bot covers a dropped human
    reserved_for: string | null;  // the dropped owner's name while a bot covers the seat
    reserved_secs: number | null; // seconds the seat stays reserved for its owner
    left?: true;                  // the owner pressed Leave: the bot plays the seat at once
                                  // (takeover_in is null); absent otherwise
  }[];
  hand: { id: number; code: string }[];   // your cards, sorted server-side
  levels: [string, string];       // rank symbol per team, e.g. ["2","5"]
  games_won: [number, number];    // games each team has won by defending at A
  banker: number | null;          // banker seat (null before first declaration of game)
  trump: { suit: string | null; rank: string; declarer: number | null } | null;
    // suit: "S"|"H"|"D"|"C"|"NT" (jokers declared = no-trump). rank e.g. "2".
  turn: number | null;            // whose action is awaited (bury/play); null during deal/declare
  // --- deal & declare phases ---
  declare_options: number[][];    // arrays of your card ids forming valid declarations, [] if you can't beat the current one
  current_declaration: { seat: number; cards: string[] } | null;
  passed: number[];               // seats done with the declare window (cleared when someone declares)
  declare_deadline: number | null; // seconds left in the post-deal declare window, to a tenth; null outside it
  // --- play phase ---
  trick: { leader: number; plays: { seat: number; cards: string[] }[] } | null;
  last_trick: { leader: number; plays: { seat: number; cards: string[] }[]; winner: number; points: number } | null;
  attacker_points: number;        // points captured by non-banker team this round
  ready: number[];              // seats that confirmed the round end;
                                // the round advances only when every
                                // CONNECTED human appears here
  kitty_count: number;            // 8 during play, shown face-down
  // --- round_end / game_over ---
  round_result: {
    attacker_points: number;      // FINAL TOTAL, kitty bonus already included
    kitty_points: number;         // the (multiplied) kitty portion OF that total, else 0
                                  // trick points alone = attacker_points - kitty_points
    kitty_cards: string[];        // revealed at round end
    winner_team: 0 | 1;
    level_change: number;         // levels gained by winner
    next_banker: number;
    new_levels: [string, string];
    old_levels?: [string, string]; // each team's level the round was played at: before the
                                  // climb, and on a won game before both restart; absent
                                  // from an older server
    game_over: boolean;           // false in rooms: a table plays on
    games_won: [number, number];
    point_scored: boolean;        // this round won a game (a defence at A); levels restart
  } | null;
  message: string | null;         // transient info line ("Alice declared Hearts", "Throw failed \u2014 forced to play S3+S3", ...)
  watchers?: {                    // who watches this table one round behind ("Watching a table")
    count: number;                // watching now
    told: number;                 // bumps once per "is watching" toast; at most one per table per 30 s
    joined: ({ name: string; look: string } | null)[];  // who that toast tells of: a
                                  // leaderboard-listed watcher by name and companion look, anyone else null
    named: string[];              // the listed watchers now, at most two
  };
  notice: {                       // outlives `message`; null when there is none
    id: number;                   // bumps per notice, so a client dismissal binds to one notice
    kind: "failed_throw";
    seat: number;
    attempted: string[];          // what the player tried to throw
    forced: string[];             // what the engine made them play instead
  } | null;
}
```

`message` is cleared by the very next play at the table, which with bots is about
0.7 s. A `notice` survives eight further plays, the rest of the current trick plus
the next one, so a refused throw can still be read after the fact. It carries the
ATTEMPTED cards, which `message` never did, and never the opposing card that beat
the throw: that is hidden information the thrower has not earned by throwing. A
client may dismiss a notice early; dismissal is per-viewer and is never sent to the
server, so one player dismissing does not blank it for anyone else.


## Codes

Room codes, pair codes and table codes are one space: 4 characters from
`ABCDEFGHJKLMNPQRSTUVWXYZ23456789` (no `I`, `O`, `0` or `1`). A new code is
never the code of a live room or queued table, so a code names at most
one thing. A queued table's code becomes its room's code when the table
starts (see "Table codes"). Codes are compared after
trimming and uppercasing.

A client opens any code with one `table_peek`: a live room's code answers with
its seats, a queued table's with the table form (see "room_seats"), and
anything else (a closed table's, nothing) with `room_not_found` carrying
`peek`. Then a room is joined with `table_join {code, seat, expect: "room"}`
and a queued table with `table_join {code}`. The peek changes nothing on the
server. `code_lookup` is retired (`error` with code `retired`, counted). Invite
links are `/?code=CODE`; `/?room=CODE` and `/?party=CODE` read as one.

## Flow

1. `create_room` → one `room` message with the code, then the game starts with a bot in every other seat; others `table_join` to claim a bot's seat.
2. **deal**: cards are dealt one at a time (~10s for the full deal); each new state shows your hand growing and every player's `cards_left`. At ANY point during dealing, a player holding a valid declaration (`declare_options` non-empty) may send `declare`: single trump-rank card sets that suit; a pair of trump-rank cards beats a single; a joker pair beats both and declares NT. `turn` is null throughout — declaration is a race, not a rotation.
3. **declare**: a short grace window (~5s) after the last card so anyone can still (over-)declare. `pass_declare` marks you done (you appear in `passed`); the window closes when every connected human has passed or the timer runs out — a new declaration resets both. If nobody declared at all, the server flips the kitty to fix trump. First round: first declarer's seat becomes banker; later rounds the banker is fixed by rotation and declaring only sets the suit.
4. **bury**: banker's hand shows 33 cards (25 + 8 kitty); banker sends `bury` with 8 ids.
5. **play**: `turn` rotates; send `play` with card ids. Server validates follow rules, resolves tricks (`last_trick` updates, `trick` resets to winner leading).
6. **round_end**: `round_result` populated; every connected human sends `next_round` before the next round starts (banker/levels advance per result).
7. A successful defence at level A scores a game: `point_scored` is set, `games_won` increments and both teams restart at the room's start level. Rooms never reach `game_over` (they are created with no game limit); the phase exists for engine games with a limit.

## Table messages

One family of `table_*` messages works at any table, whether the socket waits
in the queue (alone or at a waiting table) or sits in a room's game. The server rewrites each into the message that place already
handles, so every check, rate limit and refusal of that message applies; the
frames that come back (`room`, `queue_state`, `room_seats`, `chat`,
`table_chat` and the rest) are that message's. The messages it rewrites into
are the server's own: a client that sends one gets `error` with code
`"retired"` ("This page is out of date. Reload to play."), and nothing else
happens.

| type | fields | in the queue | in a room |
|------|--------|--------------|-----------|
| `table_move` | `seat`, optional `from`, `who` | `table_move` | refused: "Game already started." |
| `table_start` | optional `on: boolean`, `panel_seq` | `table_start`; `on: false` is `table_unready` | refused, as `table_move` |
| `table_start_now` | optional `panel_seq` | `table_start_now` | refused, as `table_move` |
| `table_start_bots` | optional `panel_seq` | `queue_start_bots` | refused, as `table_move` |
| `table_allow_joiners` | `on: boolean` | `table_allow_joiners` | `allow_joiners` |
| `table_start_level` | `start_level` | `table_start_level` | refused, as `table_move` |
| `table_bot_level` | `level` | `table_bot_level` | refused, as `table_move` |
| `table_chat` | `text` | `table_chat` | `chat` (logged) |
| `table_leave` | — | `queue_leave`; with an invite Join waiting for its handover, `leave_room` | `leave_room` |
| `table_join` | `code`, `name`, optional `seat`, `token`, `expect: "room"` | a live room's code: `join_room {room: code}`; else a queued table's code: `queue_join {code}`; a code that names neither: `room_not_found` with `expect: "room"` (a resume, a room's link, a peek that showed a room: the page ends the dead room), else `table_not_found`; no code: `room_not_found` | `join_room`, refused from a seat as ever |
| `table_peek` | `code` | `peek_room {room: code}` (a room's or a queued table's code) | `peek_room`, refused from a seat as ever |

The retired names, each refused with `"retired"`: `swap_seats`,
`lobby_ready`, `table_unready`, `start_game`, `queue_start_bots`,
`allow_joiners`, `set_start_level`, `chat`, `leave_room`, `queue_leave`,
`join_room`, `queue_join` with a `code` (without one it is the search),
`peek_room`, the created room's old lobby controls `add_bot`,
`remove_bot`, `remove_player`, `set_ranked`, the Duo made by its own code
`party_create`, `party_invite`, `party_join` (a Duo is made at a table; see
"Duo tables"), and the ready check's `match_accept`, `match_decline`.

`/healthz` carries `legacy_messages`: since the process started, how many
times each retired name arrived on a socket, and `create_room` without
`start: true` (still answered). Only messages from a client count; the
server's own start of a queue table does not. Plain counts, nothing else.

## The table frame

`{type: "table", code, phase, mode, you, opener, seats, settings, timers, your_ready, waiting_for, chat_log}`
describes the table a socket sits at the same way whether it is a queued
table (`phase: "open"`: alone or waiting) or a room in play (`phase:
"playing"`). Before a game it is the table: the web client draws the
queue's table from it alone and reads `queue_state` only for the search.
The frames it replaces are still sent, unchanged, for clients from before
it; a room's client does not read it yet. Design and field mapping:
`docs/design/TABLE_FRAME.md`.

- `seats`: four, in seat order, each `{seat, team, state, name, you, ready,
  reconnecting, since, sit, pair, leader, left}`. `state` is `"taken"`,
  `"open"` (empty; a bot fills it when the game starts), `"held"` (kept for
  a Duo opener's friend) or `"bot"` (a bot plays it in the game; `left`
  when its owner pressed Leave). An open or held seat has `name: null`.
  A waiting table's seat may also have `ring`, as in `state`.
  `ready`, `since`, `sit`, `pair` and `leader` are `queue_state.table`'s
  seat fields (`ready` is null in a room; `sit` null alone and in a room);
  `reconnecting` is a person's seat whose socket is gone.
- `mode`: `"ranked"` or `"casual"`. `opener`: the opener's seat.
- `settings`: `{allow_joiners, start_level, bot_level}`; `allow_joiners` is null in a
  room that never takes joiners (a test room).
- `timers`: `{bots}`: `queue_state.table.timer`'s `{at, name, you}` (alone:
  your entry's own `bots_at`), null when no timer runs and in a room.
- `your_ready`: whether your Ready is in (null in a room); `waiting_for`:
  as `queue_state.table` (alone: a Duo partner yet to tap), null in a room.
  Both are signals: the owner's Start never waits for them.
- `chat_log`: the key the table's chat frames carry: `table_chat.table`
  (null alone) or, in a room, its code.

Sent in the open phase right after every `queue_state` that holds your
entry (`queued`, not `elsewhere`), on the same socket; in a room, in every
broadcast right after your `state`, only when it differs from the last one
your socket got (nothing in it counts down), and always to a fresh socket.
A Join waiting for its handover gets none until it holds the seat.
`queue_state {queued: false}`, `queue_removed`, `match_started` and `left`
end a table as before. Names only: no account id, rating, device key or
resume token. The offline server does not send it yet.

## Matchmaking queue

Signed-in players can queue for a rated game instead of sharing a room code.
Invite rooms (`create_room` / `table_join`) are unchanged. Every queue message is
sent from the lobby (a socket that holds no seat); a seated socket may send only
`party_leave`, and anything else is refused with code `in_room`, except the
`table_*` names of "Table messages", which reach the socket's room. Times
(`since`, `expires_at`, `bots_at`, a table's `timer.at` and seat `since`) are
Unix seconds from the server clock. Refusals are `error` frames with a `code`.

### Client → Server

| type | fields | effect |
|------|--------|--------|
| `queue_join` | optional `party_id`, optional `mode` (`"ranked"`, the default, or `"casual"`), optional `allow_joiners` (default `true`), optional `start_level` (default `"2"`), optional `bot_level` (`"beginner"`, `"standard"`, the casual default, or `"advanced"`, the only ranked one), optional `duo` (default `false`) | queue alone, or (a Duo's leader only) as the Duo; a Duo's member always queues as the pair. An entry is seated with, offered and starts only tables of its own `mode`: a casual one never meets a ranked one, and its table or bot game is an unrated room. Guests may queue in either mode. Any other `mode` is refused with `bad_mode`; while queued, `queue_join` keeps the entry's mode. `allow_joiners` and `start_level` are your own table's settings (see "Table codes"); a ranked table refuses any level but `"2"` with `ranked_level_fixed` and `bot_level` `"beginner"` or `"standard"` with `ranked_bots_fixed`. `table_join {code}` sits at a queued table instead, in its mode and with its settings. `duo: true` opens your own table with your partner seat held for a friend (see "Duo tables"); a non-boolean is `bad_setting`, and a Duo's member queues as the pair, holding nothing |
| `table_allow_joiners` | `on: boolean` | your table's Allow joiners, alone or at a waiting table; only the table's opener (its leader, for a pair) may switch it, anyone else is refused with `not_opener`, and the whole table takes it. 20 per account per minute (with `table_move`) |
| `table_start_level` | `start_level` | your casual table's starting level: the opener only (`not_opener`), never at a ranked table (`ranked_level_fixed`), `bad_start_level` for an unknown level. A real change clears every Start at the table |
| `table_bot_level` | `level: "beginner" \| "standard" \| "advanced"` | your casual table's Bots (see "Table codes"): the opener only (`not_opener`), never at a ranked table (`ranked_bots_fixed`), `bad_setting` for any other value. A real change clears every Start at the table |
| `table_leave` | — | leave the queue; at a waiting table this frees your seat. A Duo member's leave ends the Duo for the leaver only (see "Duo tables") |
| `table_start` | optional `on: boolean`, `panel_seq` | a joiner's Ready at its waiting table (a Duo's member its own tap): a signal, its seat's `ready` until taken back; it never starts the table. From the table's owner (an older page) it is the owner's Start, `table_start_now` (a Duo's leader alone: `table_start_bots`). With `panel_seq` (see `queue_state`) a tap sent against a panel you no longer see is refused with `panel_changed`; without it, the owner's tap within 5 s of gaining the table is refused the same way, so a Ready sent just before is never a Start |
| `table_start {on: false}` | — | take back your Ready before the table starts (the same who as `table_start`: a Duo's member its own tap, alone too; also `table_unready`); `not_seated` alone outside a Duo; nothing to take back is no change |
| `table_start_now` | optional `panel_seq` | the owner's Start at its waiting table (the opener's leader; `not_opener` for anyone else): it starts at once with everyone seated and connected, Ready or not, bots in the empty seats; a joiner whose socket is gone leaves at the start; `partner_unavailable` while the owner's own Duo partner is not connected. Nothing else starts a waiting table but its bots' timer, four people and every Ready in included. `panel_seq` and the 5 s grace as `table_start` |
| `table_move` | `seat`, optional `from` and `who` | move yourself to an empty seat at your waiting table: singles only (`pair_seats_fixed`), before your Start (`already_ready`); `seat_taken` for a seat someone holds, `bad_seat` for anything but 0-3. With `from`, another person's seat, and `who`, that seat's `sit` token as the opener confirmed it, the table's opener (its leader) moves that person instead (`not_opener` for anyone else, `bad_seat` for an empty `from` or your own pair's, `seat_changed` when `who` is missing or no longer that seat's sitting, so a delayed move never lands on whoever sat after): a single to the empty `seat`, a pair as one to the two seats of `seat`'s team (both free, the person at `from` into `seat`), never into a held seat (`seat_taken`); it takes back the moved entry's Start. 20 per account per minute |
| `table_here` | — | answer the "still here?" prompt (`queue_state.still_here_until`); any other queue message from the table answers it too |
| `table_chat` | `text` | a chat line to everyone at your table (`not_seated` when you are not queued): your waiting table, or while you wait alone your own table, which only you (and a Duo partner) hear. Validated as room `chat` is: trimmed, at most 300 chars, an empty line ignored; 30 per person per minute (`rate_limited`). Kept in memory only (the last 50), never in a log. Lines sent alone merge into the waiting table you sit at, in time order, and either log is the room's opening scrollback (`chat_history`) when the game starts |
| `table_start_bots` | optional `panel_seq` | alone in the queue: leave it and start a rated game at once: solo = you + 3 bots; pair (leader only, its partner connected: `partner_unavailable`; the partner's Ready not needed) = the pair (seats 0+2) vs 2 bots. At a waiting table it is the owner's `table_start_now`, and a joiner's Ready |
| `queue_wait_players` | — | "Only tables with people" on (leader only for a pair): the entry keeps its wait, place in line and seat, but its own timer never starts a bot game (`bots_at: null`, `wait_players: true`); it still sits at a table and rides a switch-off player's timer there. Leaving and queueing again turns it off |
| `queue_allow_bots` | — | undo `queue_wait_players` (leader only): the entry's timer is due 60 s from now (a new `bots_at`); the wait itself is kept |
| `party_leave` | — | leave your Duo; it dissolves and the other member is told. A queued Duo splits, as `table_leave` does (see "Duo tables") |
| `open_table_join` | `room`, `seat`, optional `panel_seq` | take that seat at the open table offered to you (see "Open tables"); the first confirm wins |
| `open_table_wait` | — | keep looking instead; the offered table is not offered again by itself in this search (a fresh `queue_join` forgets it) |
| `open_table_show` | optional `room` | show again the offer of an open table you waited on (the bar's chip), with a fresh 20 s |

Error codes: `signed_in_only` (guest), `in_room`, `rate_limited`
(`queue_join` 10 and `party_leave` 20 per account per minute), `not_leader`,
`bad_party`, `party_changed`, `partner_unavailable` (the
partner has no lobby socket), `not_queued`, `not_seated` (`table_start` while
not at a waiting table), `start_failed`, `in_queue`,
`not_in_party`, `cooldown` (with `cooldown_until`: you left a table you
joined, see "Open tables"), `no_offer`, `bad_seat`, `seat_taken` (another
newcomer confirmed that seat first; the offer is re-sent without it, or the
seat of a `table_move` is held), `table_closed`, `pair_seats_fixed`,
`already_ready`, `seat_changed` (an opener's `table_move` named a sitting that has left that seat; a fresh `queue_state` follows), `panel_changed` (a fresh `queue_state` follows),
`table_not_found` (no queued table has that `code`), `own_table`,
`table_full`, `same_device` (a device of yours already sits at that table),
`not_opener`, `ranked_level_fixed`, `ranked_bots_fixed`, `bad_start_level`, `bad_setting`. A signed-in
account with a connected seat in a ranked game in play is refused
`queue_join`, `table_start_bots` and `open_table_join` from any
other socket with `account_in_game`.

### Server → Client

- `queue_state {queued, count, mode?, since?, front?, party_id?, leader?, bots_at?, wait_players?, bots_paused?, table?, offer?, open_tables?, replaced?, panel_seq?, start_held?, still_here_until?, code?, allow_joiners?, start_level?, bot_level?, opener?, duo?, held_seat?, duo_ready?, you_ready?, back?}`:
  your entry, after every change to it or to its table, and on reconnect.
  Not queued, `back` is a Duo seat you left that the server keeps for you,
  `{code, duo: true, until, room?, seat?}`: your Duo table, left while still
  alone at it (Leave or a drop), kept with its code, settings and chat for
  5 minutes (`until`), or a partner's seat its opener's table holds again;
  Rejoin Duo, `table_join {code, rejoin: true}` in that window, takes it
  back as it was. With `room: true` (no `until`) it is your `seat` in the
  room your standing Duo last started from the queue, left by choice;
  `table_join {code, seat, expect: "room", rejoin: true}` takes it back. A
  `rejoin` join takes back only that kept seat: anything else (the seat
  taken meanwhile, another room or code, the window over) joins nothing and
  is answered with your `queue_state`, without `back` once nothing stands,
  and no error. When a kept partner seat is taken by someone else, its
  leaver is sent an idle `queue_state` without `back` at once. A
  `table_leave` while not queued gives a kept table or seat up.
  `mode` is the search's mode (`"ranked"` or `"casual"`). The table
  fields (`table`, `code`, `allow_joiners`, `start_level`, `opener`,
  `held_seat`, `you_ready`) are sent until the table frame's step 3
  (`docs/design/TABLE_FRAME.md` "Migration") and unread by the web client,
  which takes them from the table frame that follows. `code`,
  `allow_joiners` and `start_level` are your table's, alone or at a waiting
  table (see "Table codes"); `opener` is true when you opened it (always,
  alone), so you set its level and Allow joiners. `duo` is true for a Duo
  table's opener and for both members of a Duo made there; `held_seat` is
  the seat your entry holds for your friend (2 while alone), else the
  table's `held_seat`, or null.
  `bots_at` is when this entry's own timer starts a bot game (60 s after
  joining, or after `queue_allow_bots`); it is null and `wait_players` is true
  while the switch is on. `front` marks an entry put back at the front after
  its room failed to start. `table` is null while you are alone in the queue,
  else your waiting table:
  `{id, code, opener, held_seat, held_seats, seats, you, timer, ready, of, you_ready, waiting_for}`
  (`code` the table's code, `opener` the opener's seat, `held_seats` the
  empty seats held for a Duo opener's friend, at most one, and `held_seat`
  that seat, else null). `seats` has
  four items in seat order (team 0 at seats 0+2), `null` for an empty seat (a
  bot plays it), else `{name, you, ready, reconnecting, since, sit, pair, leader}` (`sit`: an opaque token, fresh each time someone sits down and kept through moves);
  `you` is your seat; `timer` is `{at, name, you}` (the earliest `bots_at`
  among the table's switch-off entries, named by that entry's leader) or null
  when every switch is on; `ready`/`of` count people; `waiting_for` names the
  other entries (by leader) yet to tap Start. `replaced: true` tells an older
  socket that a newer one of the same account now holds the entry (one entry
  per account). Older clients ignore `table`. `offer` is an open table
  offered to you now, `{room, seats, pick, expires_at, round_end}`: `seats`
  in seat order, each `{name, bot, open}` (`open`: you may take it), `pick`
  the seat picked for you; null when none is. `open_tables` counts the open
  tables you waited on that can still be joined; `bots_paused` is true while
  an offer is up or such a table exists, and `bots_at` is then null (the
  wait stands still and runs on from where it stopped). Only the waiting-table owner gets `start_held: true`
  while their Start waits for room capacity. Cancellation clears it even if the panel stays the same. `panel_seq` is a
  number, increasing across the server process, that changes whenever what
  your panel shows changes kind or target (alone, an offer of one room, a
  waiting table) and stays put across re-renders of the same panel; send it
  back with a Start or Join so a tap aimed at one panel never acts on the
  next. `still_here_until` is set while you are asked "still here?" at a
  waiting table with no timer: answer before then or you leave (`idle`).
- `presence {tables, playing, waiting, ranked, casual}`: to every lobby socket
  when the counts change, at most once per second, and at once to a new lobby
  socket when any is above zero. `waiting`: people queued, including those
  at waiting tables (`queue_state.count` is the same number); `tables`: games in
  play that a newcomer could join (a seat open, Allow joiners on, someone
  connected), ranked or casual; `ranked` and `casual` split `tables` by mode;
  `playing`: connected people seated at those tables. Counts only, no names
  or codes.
  To a socket that may watch (`SPECTATE_ENABLED=1` for everyone, or a signed-in
  account listed in `SPECTATE_ACCOUNTS`) it also carries `watch` (tables that
  can be watched and have a free place) and `rerun` (a finished ranked round
  can be replayed); an older client ignores both, and without them the line
  is not a link.
- `table_chat {table, id, seat, name, text, t}`: a line of your table's
  chat, to everyone there, the sender included; `table` is the waiting
  table's id, or null while you wait alone; `id` counts up per table, `seat`
  is the sender's seat (alone: the seat you take against bots), `t` Unix
  seconds.
- `table_chat_history {table, messages}`: the table's chat so far (each
  `{id, seat, name, text, t}`), replacing what you hold: when you sit down at
  a table that has some, when a newcomer's lines from alone merge in (to
  everyone there; every line then takes a new id), or when you come back.
  A merged line from someone no longer at the table keeps its `name` and has
  `seat: null` (an ordinary named line, never yours); the room's opening
  `chat_history` carries it the same way.
- `table_moved {name, seat, your_team, by?, you?, team_changed?}`: to
  everyone else at your waiting table when `name` moved to `seat`;
  `your_team` says whether that seat is on your team. When the opener moved
  someone, `by` names the opener (who hears nothing), and the people moved
  hear `you: true` and `team_changed` (whether they are on the other team
  now). It comes right after the `queue_state` that shows the new seats.
- `first_joiner {name, seat, move_secs, round_end}`: once per game started
  alone (`table_start_bots` or the entry's own timer), to its people, when the
  first newcomer's Join lands. `move_secs` is the move clock that runs from
  now on (null without one); `round_end` says the newcomer plays from the
  next round.
- `match_started {match_id, room, rated}`: the room was created and started
  for you; `match_id` is the waiting table's id, or null for a game started
  alone (`table_start_bots` or the entry's own timer). It arrives with the
  usual `resume`, `chat_history`, `room` and `state` frames: the socket now
  holds its seat exactly as after `table_join`. `room` and `state` of such a
  room carry `matched: true`. There is no ready check before it. After
  `open_table_join` it is `match_started {match_id: null, room, rated,
  joining: true, seat}`: the seat is yours from the handover (see "Open
  tables").
- `match_cancelled {match_id, reason: "server_error"}`: the room could not be
  built; a `queue_state` follows. You were never left in a room: you are back
  in the lobby and queued at the front, unseated, even if its `resume` or
  `match_started` frames already reached you.
- `queue_removed {reason, cooldown_until: null, by?}`: you are out of the
  queue, with no cooldown: `away` (your socket was gone over 10 s alone, 60 s
  alone with "Wait for people" on, or 60 s at a waiting table, or was gone
  when the table's timer started it), `idle` (2 minutes at a waiting table
  without tapping Start or sending anything; at a table with no timer, 30 s
  after the "still here?" prompt) or `in_room`. For a pair, `by` names the member who left, and both
  members get it.
- `party {party_id, code, table, you_lead, members: [{name, leader, you}], expires_at}`.
  Every Duo is made at a table, so `table` is always true: it has no code of
  its own, and `code` is its table's while it is queued, else empty.
- `party_closed {party_id, reason, by?, you?}`: `left` (`by` who left) or
  `expired` (5 minutes without queueing).

### Matching

`server/shengji/api/matchmaking.py`; the numbers are named constants there.
Seating runs on every join and every 2 s:

1. Waiting entries (not at a table) are ordered front first, then longest
   wait. A pair is one entry at the mean of its two ratings.
2. Each takes a free place at an existing waiting table first, else opens a
   new table with the next waiting entry. Below 5 people queued (at tables or
   not) anyone sits with anyone; from 5, only within the entry's rating
   window: ±100 for its first 20 s, ±250 until 40 s, then any. Tables never
   merge.
3. Seats fill in arrival order, partner first: seat 0, then 2 (the first
   one's partner), then 1 and 3 (the other team). A pair takes seats 0+2 or
   1+3, whichever team is free (so a pair sits across from two singles);
   with neither free it waits for another table. Nobody is re-seated while
   waiting except by their own `table_move`; a leaver's seat is simply free,
   and a table left with one entry dissolves (that entry is alone again, its
   tick gone, its own timer kept).

A waiting table starts, with bots in its empty seats, when it has four
people, when every entry at it has tapped Start, or at its timer. The first
two wait while a member is reconnecting; the timer does not, and an entry
whose socket is still gone at that moment leaves (`away`). An entry alone in
the queue starts with bots at its own `bots_at`. The room is an ordinary
rated room (ratings are the round-start snapshot of signed-in seats); the
server records on it the table it came from and how many people sat there.

A queued socket that closes keeps its place for 10 s alone (60 s alone with
"Wait for people" on), 60 s at a waiting table (its seat shows `reconnecting`, its Start is kept); a new socket
of the same account within that time takes the entry back. After that the
entry is dropped with `queue_removed {reason: "away"}`. A seated entry that
has not tapped Start and sent nothing for 2 minutes is dropped with
`queue_removed {reason: "idle"}`; at a table with no timer it is first asked
"still here?" (`still_here_until`) and dropped 30 s later unless it answers. A disconnected entry that is not seated is
not seated while it may still come back. `create_room` or `table_join` that
seats the socket ends its queue entry (and frees its seat); a failed join
leaves it queued.

### Table codes

Every queued entry has a table code, from the moment it joins: alone, the
code of its own table (`queue_state.code`, with `table` still null, so an
older client sees no change). A waiting table takes its opener's code when
it forms and keeps it for its whole life, and every seated entry's own code
still leads to that table. When the opener leaves, the table keeps the code
(the next person takes the opener's controls, not the code); when one entry
is left alone, that entry keeps the table's code as its own, and its earlier
code names nothing. When the table (or the lone entry's bot game) starts,
the room takes the table's code, so an invite link `/?code=CODE` made before
the game still opens the room after it. A code is released when its entry
leaves the queue, unless its table still sits; a departed opener that queues
again gets a fresh code.

`table_join {code}` (the link, or a typed code whose peek answers with the
table form) seats you at that table: opening it with its host when the host is
alone, in the table's mode and with its settings, outside the rating window
and whatever Allow joiners says. Every other queue rule holds: the cooldown,
the account-in-game refusals, one device per table (`same_device`), a full
table (`table_full`); a guest joins a ranked table at the guest rating, as
from Play. Already queued elsewhere: `in_queue`.

A table's settings are the room's when it starts. Allow joiners (default
on): off, Play seats no stranger with the table and offers it no open
table, and the room starts with Allow joiners off; its code still works.
Starting level: a ranked table starts at `"2"`, fixed; a casual table's
opener picks it (`queue_join start_level`, `table_start_level`). Bots
(`bot_level`): a ranked table is `"advanced"`, fixed (`ranked_bots_fixed`),
and plays the served bot; a new casual table starts at `"standard"`
(`matchmaking.py` `CASUAL_BOT_LEVEL`). At `"standard"` every bot seat of the
room plays the relaxed level (`server.py` `RELAXED_BOT`: the served bot's declare and bury, card
play by the S136 search-free scorer with near-best softmax noise, policy
`<served name>-relax-sf516617b8-t1-d4`) in place of the served bot, for the
whole game; `"advanced"` plays the served bot. Each `round_start` record
names the policy (`bot_policy`) and carries `bot_level`. Without its scorer
package a Standard room plays the served bot and logs `bot_level: "advanced"`.
The opener sets it (`queue_join bot_level`, `table_bot_level`); a real
change clears every Start at the table. Both levels are seated with
strangers and offered as open tables as Allow joiners says; a stranger seated
at a table plays at its level, the opener's, as for Starting level. Allow joiners is the opener's switch too. The settings belong to the whole table,
so they stay when its opener leaves.

### Duo tables

`queue_join {mode, duo: true}` opens your own table, as Play does, with the
seat opposite you held for a friend (`held_seat`). There is no Duo code: the
table's code and its invite link are the Duo invite. The held seat is never
a stranger's: Play seats strangers in the other two seats only (under Allow
joiners, as at any table), a Duo opener is offered no open table while it
holds the seat, a seated stranger cannot `table_move` into it
(`seat_taken`), and a Duo opener opens its own table and never sits at
another's (two Duo openers never share one). A table that starts first
plays a bot in it.

The first single who joins by the table's code (`table_join {code}`) takes
the held seat, and the two become one paired entry (`queue_state.duo`, a
`party` with `table: true`). From then on it is a pair: seated together,
matched and moved as a unit, and a ranked Duo is rated as a pair. Each
member taps Start (`table_start`, either member, alone or at a table): the
pair counts as two in the table's `ready`/`of` and is ready once both have
tapped, and both taps made while alone carry to the table it sits at.
Alone, `queue_state.duo_ready` counts the taps and `you_ready` is yours;
the pair keeps searching, and `table_start_bots` (its leader) still starts
it with bots at once. Later code joiners, and a pair joining by
the code, take the open seats as at any table.

Before the game, one Leave (`table_leave` or `party_leave`, from either
member) ends the Duo for the leaver only; the other is told with
`party_closed {by}` and keeps the table, its seat and its code. When the
partner leaves (or signs in from a guest, takes a seat elsewhere or stays
away), the Duo's taps are cleared and nobody moves: at a table the opener
opened (or alone), its seat is held again for the opener; at someone
else's table the opener stays on as a single with nothing held, and no late
friend is promised a seat (its code, like any non-opener's, is not the
table's). A held seat is always its table opener's, so its invite code is
the code the room takes. When the opener leaves, the partner keeps the opener's code and, at
its own table, becomes the opener, and nothing is held. After the game the
pair stays paired: its leader's `queue_join {party_id}` queues the two again,
and the Duo ends 5 minutes after it last left the queue unless it queues.

A Duo table that starts while its seat is still held plays a bot there, and
the room remembers the seat: a `table_join` by the room's code that names no
`seat` takes that bot's seat first (the friend arriving late; at a ranked
room through the invite path, as any invite). A join that names a seat,
and every later join, choose as usual.

### Open tables

A room in play, ranked or casual, is an open table while it has a bot seat, a
person connected and "Allow joiners" on (`allow_joiners`, any seated person
may send `{type: "table_allow_joiners", on}`; default on, created rooms included).
A test or evaluation room never is. Each open table has a mode: ranked
(queue-matched) or casual (a created room, or a casual queue room), and the queue offers it only to
entries of that mode. A newcomer who taps Play goes, in
order, to a waiting table if anyone is queued, else is offered the open table
with the most people (`queue_state.offer`, 20 s), else waits alone. A
signed-in entry not at a waiting table is offered one, at its join and
whenever a table opens; guests never are. A single may take any open seat. A
queued pair is offered a table only when two partner seats (opposite each
other) are open there, and gets those two together: each member's `offer`
has `pick` (its own seat) and `partner: {seat, name}` (null for a single);
neither picks, and either member's `open_table_join` takes both seats. The
pair is seated at one handover, when both seats can change hands, and both
are unranked for that round. Either member's `open_table_wait` is Wait for
both, at no cost. If either member leaves or drops before the handover, both
Joins end (the other gets `left {reason: "partner_left", message}`); only
the member who confirmed pays the join-then-leave cost for a leave. A table you waited on (or let
lapse) is not offered again by itself in this search (a fresh `queue_join`
forgets it; a table you joined and left stays barred); while it can still be joined your bot
wait is paused and `open_tables` puts a chip on the bar.

`open_table_join {room, seat}` takes any open seat (the lone player's
partner is picked by default). The bot keeps playing it until the handover:
at once if the seat owes nothing (dealing, declaring, someone else's bury, a
trick it already played to, a round end), else at the end of the current
trick, never in the middle of its bury. Until then the newcomer's socket gets
the seat's `state` frames with `joining_you: true` (with `hand` and
`declare_options` empty: the seat's cards arrive at the handover) and may send only
`table_leave`; the table's frames carry `joining: [{seat, name, when}]`
(`when: "trick"`, then `"round"` for someone seated at a round end, who plays
from the next round). At the handover the socket holds the seat as after
`table_join` (`resume`, `chat_history`, `state`).

A newcomer seated mid-round at a ranked table is not rated for that round
(its `round_result` carries `unranked: "joined"`) and is rated from the next.
Leaving it before the handover, or leaving (or being away or taken over at
the end of) the round they joined mid-way: the seat is a bot's again and that
table is never offered to them again; at a ranked table `queue_join` is also
refused with `cooldown` for 1 minute, and after a seated leave their next
rated round anywhere is capped as a leave (kept in server memory). Leaving a
casual table costs nothing more, and neither does leaving at a round end, so
a casual table's frames never set `joined_round`.

A ranked table's invite link (its room code; "Copy invite link" stays in
the game menu) is the table's consent: `table_peek` answers `room_seats` with
`ranked: true`, `full` and `claimable` on the seats a newcomer may take, and
a signed-in account that holds no seat there joins with `table_join {code,
seat?}` exactly as from an offer (pending until the handover, first round
unranked), even with Allow joiners off. The cooldown, never-again and
carried-cap rules apply as to any newcomer. Refusals: `ranked_sign_in` for a
guest ("Sign in to join a ranked table."), `table_full` when no seat is
open, `seat_unavailable` when the chosen seat went, `cooldown`, and
`table_left` (they left this table after joining it).

From a round boundary, a seat whose player has been away (move timer) for
the whole previous round is offered too (`open: true` with the player's
name). Its player keeps it by tapping I'm back until the newcomer is seated
(the newcomer then gets `left {reason: "reclaimed", message}` and is back at
the front of the queue); once seated, the away player gets `left {reason:
"seat_given", message}`. A game that ends before the handover sends `left
{reason: "table_closed"}`.

## Watching a table

A watcher never opens a room's socket: it reads finished rounds over HTTP
(`server/shengji/api/spectate.py`). Off unless `SPECTATE_ENABLED=1`, or for a
signed-in account whose id is in `SPECTATE_ACCOUNTS` (comma-separated account
ids, a deployment secret); anyone else gets 404 from both endpoints. A listed
account may watch any live table's last finished round.

- `GET /api/watch?mode=&skip=&w=&e=&q=` picks a table and answers with its latest
  finished round: `{table, watcher, mode, live_round, code, rerun, waiting,
  round, seat, players, finished, events}`. `events` are the saved games'
  allow-listed records with every card shown; `seat` is the banker. Each
  `round_start` player carries `look`, the seat's companion look as the round
  began (null for a bot or a seat its person had left), masked as the name
  is: a rerun's unlisted seat is `tractor/red`. With no
  table it answers a recent finished ranked round (kept across server restarts)
  with `rerun: true`, its players
  named as the leaderboard shows them: a player it lists keeps their name, a
  bot its name, and anyone else is `Player 1` to `Player 4` by seat (in every
  record); with
  neither, 404. With no `skip` the pick is the `mode` first, then the table
  furthest into its game. With `skip` (Next table) it is the table after
  `skip` in one fixed order, the `mode` first and then by table id, wrapping
  round, so successive Nexts visit every table in turn; `skip` itself when no
  other table can be watched (never the rerun in its place), and the first
  pick's rule when `skip` names no table.
- `GET /api/watch/{table}?after=N&w=&e=&q=` follows that table: its round after `N`
  once finished, else `{waiting: true, live_round}`. 404 once the table cannot
  be watched.
- `w` is the watcher token (the first answer gives one when a read sends
  none), `e` the reader's Watch session (default 0) and `q` the read's
  number within that session (from 1; default 0). The web client makes
  its token (32 hex) before its first read and keeps it for the browser tab or
  app session, and counts its sessions there, one more each time the watch
  screen opens, and its reads within each; every read carries all three and
  every leave the token and session. The server keeps where each
  token counts and the highest session admitted for it (server-side only): a
  token counts at one table at most, and a pick or a follow that counts it at
  a table drops it from every other. A read from an older session than one
  admitted, from a session that has left, or numbered below the read that
  counted the token (a pick overtaken by a later Next), is answered and
  counted nowhere;
  within the session the read numbered highest wins, a pick or a follow
  alike (the client sends one read at a time, so its latest read is of the
  table it draws, and a follow after a Next whose answer was lost takes the
  token back); reads without a number keep the older rule that a follow
  never moves the token. Each admission acts on the token only while it still holds it: a
  read that finishes after a newer one was admitted neither clears nor
  announces it. A full table feeds only its watchers, whether or not a read
  may renew a lease. A table counts at most 50 watchers, each until 90 s pass without a
  read or until `POST /api/watch/leave?w=&e=` (204 whatever the token) ends
  session `e`: the token stops counting wherever it counts unless a newer
  session has been admitted since, and later reads of that session count
  nowhere (for a token never admitted, the leave is kept among the latest
  1024 such for 90 s). The web client sends one watch read at a time: no
  follow while a pick (its retry included) is under way, a Next asked
  meanwhile waits for that pick and goes on from the table it drew, and a
  pick that draws no other table is followed at once by a read of the table
  on screen, so the table drawn is the table the server counts. A watch screen sends that leave as a beacon once as it closes (or
  its page goes away), and again for an answer that lands after it closed.
  A pick at another table moves the token's count there. A full table is not picked,
  not followed by a new watcher and not counted in `watch`. 30 reads a minute per
  address. `code` is set only for a casual table seating joiners now.
- Only a round whose `round_end` is logged is ever served.
- A live table's answers carry `watchers`, how many watch it now (this
  watcher among them); a rerun's carry none.
- The players are told through their `state` frame's `watchers`: the count
  with every frame, and, as watchers start watching, one more frame whose
  `told` bumps and whose `joined` lists who arrived since the last one (at
  most one a table per 30 s; arrivals in between come together; none as a
  watcher leaves). A client tells a toast only for a `told` above one it has
  already seen at that table on the same socket: the first state that
  arrives on a new socket is its baseline (a state kept from the old socket
  and drawn again is not). A watcher in the foreground reads
  `/api/watch/{table}` every 15 s while it plays a round back as well as
  once caught up, so it stays counted (a read from a counted token is no
  new arrival). The server reads the watcher's account before it checks the
  table, so no await falls between that check and the answer. The server reads a watcher's account from its
  session as it starts watching a table and keeps it by its token, server-side
  only; a watcher is named only when the leaderboard lists its account (the
  rerun rule), and no account id is ever sent.

## Reconnect & lifecycle

Rejoining with `table_join` and the stored `token` reclaims the seat, and the current `state` is resent. A disconnected seat is reclaimed by the same name (trimmed and case-folded) only after its 30-second hold; during the hold only its token (or, for a seat held by an account, that account signed in) takes it back, and the name alone is refused with `seat_reserved`. A seat its owner left with `table_leave` has no hold: its name takes it back at once. Bots act automatically after a short delay.

A room survives with **no humans connected for 5 minutes** before being deleted, so refreshes and network blips can resume the game. If the current turn's human stays disconnected for **30 seconds** (`TAKEOVER_AFTER`, in casual and timed rooms alike), the server's bot plays that turn (and keeps doing so until they reconnect); until then the seat stays reserved for them. In a room with the move timer, a dropped seat's clock stands still for at most 20 s of its time away (`AWAY_PAUSE_MAX`) and then runs on from where it stood: if it runs out inside the hold, the bot makes that one decision (no strike, the seat stays held), and a seat back after more than 20 s finds that much less left, with no `RETURN_MIN` floor. A `table_leave` does not wait: the bot covers the seat at once.

`table_leave` is the explicit exit: the seat is kept reclaimable (bots cover it, same as a disconnect) but the leaver's client should clear its saved room. The server confirms with `{type: "left"}`, after which the same connection may `create_room`/`table_join` again.
