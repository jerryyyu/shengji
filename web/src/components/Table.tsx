import { Suspense, createContext, useContext, lazy, memo, useCallback, useEffect, useRef, useState } from "react";
import type { ComponentProps, CSSProperties, ReactNode } from "react";
import type { GameState, HandCard, LastTrick, ServerMsg, StatePlayer } from "../protocol";
import { conn } from "../ws";
import { LineIcon } from "../LineIcon";
import { type Receipt, receiptOf, sameSocket } from "../stateReceipt";
import type { ConnStatus } from "../ws";
import { NEARBY_SESSION, useNearbySession, useOffline } from "../offlineMode";
import { tapHandlers } from "../tap";
import Card, { shortLabel } from "./Card";
import Hand from "./Hand";
import type { HandRects } from "./Hand";
import { DUR } from "../motion";
import Hud from "./Hud";
import { PopLayer, usePopLayer } from "../popLayer";
import RoundEndModal from "./RoundEndModal";
import TrickArea, { seatPos } from "./TrickArea";
import ChatPanel, { type ChatMsg } from "./ChatPanel";
import ChatBubbles from "./ChatBubbles";
import OpponentActions from "./OpponentActions";
import { syncBlocked } from "../chatBlocks";
import { haptic } from "../native";
import { useReviewPrompt } from "../useReviewPrompt";
import { nameWidthClass } from "../nameWidth";
import Toast from "./Toast";
import HandLine from "./HandLine";
import { leadToFollow } from "../follow";
import { followHint, followsSuit } from "../followRules";
import { shownHand } from "../dealTrump";
import { CountdownRing, TimerRing } from "./MoveClock";
import { LOW_SECS, MOVE_SECS, useMoveClockSample } from "../useMoveClock";
import { NUDGE_MS, coachFor, coachShows, isNewcomer, playsMade, recordPlay, subscribeCoach, useAccountNewcomer, useCoachSetting } from "../firstTurns";
import { showToast } from "../toast";
import { TurnClock, leadKind, nextTurnNumber, telemetry, useScreen } from "../telemetry";
import { rounds } from "../roundTelemetry";
import { bankerText, isYourTurnCue, buryHelp, buryPointsText, declareHelp, seatStatus, seatStatusParts } from "../tableCopy";
import { displayName, t, useT } from "../i18n";
import type { MessageKey } from "../i18n";
import LastTrickPanel from "./LastTrickPanel";
import LeaveSheet from "./LeaveSheet";
import { SeatHeldPill } from "./ConnectionPill";
import { useAnyTapIsBack } from "./seatHeld";
import { useFirstGameHint } from "./useFirstGameHint";
import { Portrait } from "../companion/Companion";
import { useCollection } from "../companion/feature";
import TableCompanions from "../companion/TableCompanions";
import { boardProps } from "../boards/tokens";
import { useBoard } from "../boards/use";
import type { SharedMoves } from "../companion/TableCompanions";

// the debug overlay loads on its first open, so a player's page never carries it
const XrayPanel = lazy(() => import("./XrayPanel"));
// a board's art and widgets load only at a table drawn on one
const TableBoard = lazy(() => import("../boards/TableBoard"));

/** The declare window's full length, for the countdown ring (server.py DECLARE_GRACE). */
const DECLARE_WINDOW_SECS = 5;

const LAST_TRICK_MS = 1500;
/** At a nearby table, how late a move's answer is before Play says Sending…. */
export const SENDING_AFTER_MS = 1500;
// The sweep ends a little before the finished trick is replaced, so the table never waits on it.
const SWEEP_AFTER_MS = LAST_TRICK_MS - DUR.sweep - 40;

/** "Declare ♠2 pair", plus the bare "♠2 pair" that a phone shows after one
 *  "Declare" label for the whole row. */
function declareLabel(ids: number[], hand: HandCard[]): ReactNode {
  const codes = ids.map((id) => hand.find((c) => c.id === id)?.code ?? "?");
  const first = codes[0] ?? "?";
  const code = shortLabel(first);
  const nt = first === "LJ" || first === "BJ";
  const pair = codes.length === 2;
  const full = nt ? t("table.declareNt") : pair ? t("table.declarePair", { code }) : t("table.declareCard", { code });
  const short = nt ? t("table.nt") : pair ? t("table.cardPair", { code }) : code;
  return <><span className="declare-full">{full}</span><span className="declare-short">{short}</span></>;
}

/** Local countdown: the server sends seconds-remaining with each state, and
 *  states arrive on events, not on a timer. Restart whenever the server's
 *  number changes so we never drift away from it. */
function useCountdown(seconds: number | null): number | null {
  const [left, setLeft] = useState(seconds);
  useEffect(() => {
    setLeft(seconds);
    if (seconds === null) return;
    const id = window.setInterval(
      () => setLeft((v) => (v === null ? null : Math.max(0, v - 1))), 1000);
    return () => window.clearInterval(id);
  }, [seconds]);
  return left;
}

const BOT_BANTER: Record<"bury" | "play", readonly MessageKey[]> = {
  bury: ["table.banterBury1", "table.banterBury2", "table.banterBury3", "table.banterBury4"],
  play: ["table.banterPlay1", "table.banterPlay2", "table.banterPlay3", "table.banterPlay4"],
};

function BotThinking({ phase }: { phase: "bury" | "play" }) {
  const t = useT();
  const [line, setLine] = useState(() => Math.floor(Math.random() * BOT_BANTER[phase].length));
  useEffect(() => {
    const timer = window.setInterval(() => {
      // Pick another cosmetic phrase; never repeat the currently visible line.
      const offset = 1 + Math.floor(Math.random() * (BOT_BANTER[phase].length - 1));
      setLine((n) => (n + offset) % BOT_BANTER[phase].length);
    }, 3200);
    return () => window.clearInterval(timer);
  }, [phase]);
  return (
    <>
      {/* The seat's gold edge shows whose turn it is; this status is for screen readers. */}
      <div className="thinking sr-only" role="status" aria-live="polite">
        {phase === "bury" ? t("table.choosingBury") : t("table.consideringPlay")}
      </div>
      {/* Cosmetic copy only; no card identities, scores, or search reasoning.
          Keep rotation outside the live region so screen readers are not spammed. */}
      <div className="bot-banter">{t(BOT_BANTER[phase][line])}</div>
    </>
  );
}

/** How long a refused Play's hint stays above the hand. */
export const HINT_MS = 2600;

/** How long the full-name popover stays up after a tap or long press. */
const FULL_NAME_MS = 2500;
const LONG_PRESS_MS = 450;

/** One seat round the table. `readOnly` (a watcher's table) offers no
 *  block or report: a watcher is not at the table. */
export function OpponentPanel({ player, state, readOnly = false }: { player: StatePlayer; state: GameState; readOnly?: boolean }) {
  return seatPanel(player, state, readOnly);
}

function seatPanel(player: StatePlayer, state: GameState, readOnly = false) {
  // The nameplate uses the seat's values, while the companion owns its coordinates.
  const { home: _home, ...seat } = player;
  // An active clock reads each received state's deadline, including repeated seconds.
  return <OpponentSeat key={seat.seat} {...seat} readOnly={readOnly} room={state.room} you={state.you}
                       onTurn={state.turn === seat.seat} phase={state.phase}
                       hasPassed={state.phase === "declare" && state.passed.includes(seat.seat)}
                       clockStamp={seat.turn_deadline == null ? undefined : state} />;
}

const OpponentSeat = memo(function OpponentSeat({ readOnly, room, you, onTurn, phase, hasPassed, clockStamp, ...player }: Omit<StatePlayer, "home"> & {
  readOnly: boolean; room: string; you: number; onTurn: boolean; phase: GameState["phase"];
  hasPassed: boolean; clockStamp: GameState | undefined;
}) {
  const t = useT();
  const pos = seatPos(player.seat, you);
  // a tap or long press shows the whole name; only the phone layout draws it
  const [fullName, setFullName] = useState(false);
  // a long press (or a right click) on a person's seat also offers block and
  // report, which are the game server's; a table on a device (offline, or a
  // nearby phone's) never offers them
  const [actions, setActions] = useState(false);
  const offline = useOffline();
  const canAct = !player.is_bot && !offline && !readOnly;
  const pressTimer = useRef<number | null>(null);
  const longPressed = useRef(false);
  const optionsButton = useRef<HTMLButtonElement | null>(null);
  const openedByButton = useRef(false);
  const seatRef = useRef<HTMLDivElement | null>(null);
  // the full name is drawn in the screen's pop-up layer, under the seat (popLayer.tsx)
  const nameLayer = usePopLayer(seatRef, fullName);
  useEffect(() => {
    if (!fullName) return;
    const t = window.setTimeout(() => setFullName(false), FULL_NAME_MS);
    return () => window.clearTimeout(t);
  }, [fullName]);
  useEffect(() => () => { if (pressTimer.current !== null) window.clearTimeout(pressTimer.current); }, []);
  const endPress = () => {
    if (pressTimer.current !== null) { window.clearTimeout(pressTimer.current); pressTimer.current = null; }
  };
  const takeover = useCountdown(player.takeover_in ?? null);
  // the seat's own move clock, so everyone sees whom the table waits for;
  // only the seat's owner is buzzed
  const moveClock = useMoveClockSample(player.turn_deadline, clockStamp, false);
  const status = seatStatus(player, takeover);
  const countdown = seatStatusParts(player, takeover);
  const actionPhase = phase === "bury" || phase === "play";
  const botControlled = player.is_bot || player.controller === "bot_cover";
  const backs = Math.min(player.cards_left, 5);
  const shownName = displayName(player.name, player.is_bot);
  const companions = useCollection();
  return (
    <div ref={seatRef} data-seat={player.seat} className={`opponent pos-${pos} team${player.team}${onTurn ? " on-turn" : ""}${player.connected || player.is_bot ? "" : " disconnected"}`}
         data-name-len={nameWidthClass(shownName)}
         onClick={() => {
           if (longPressed.current) { longPressed.current = false; return; }
           setFullName((v) => !v);
         }}
         onPointerDown={() => {
           endPress();
           longPressed.current = false;
           pressTimer.current = window.setTimeout(() => {
             pressTimer.current = null; longPressed.current = true; setFullName(true);
             if (canAct) setActions(true);
           }, LONG_PRESS_MS);
         }}
         onContextMenu={(event) => {
           if (!canAct) return;
           event.preventDefault();
           setActions(true);
         }}
         onPointerUp={endPress}
         onPointerLeave={endPress}
         onPointerCancel={endPress}>
      {fullName ? nameLayer.portal(
        <span className="opp-fullname" data-pos={pos} role="tooltip" style={nameLayer.style}>{shownName}</span>,
      ) : null}
      {/* the long press has no screen-reader or keyboard path, so a person's
          seat also carries an unseen button that opens the same options */}
      {canAct ? (
        <button type="button" className="sr-only opp-options" ref={optionsButton}
                aria-label={t("table.playerOptions", { name: shownName })} aria-haspopup="dialog" aria-expanded={actions}
                onClick={(event) => { event.stopPropagation(); openedByButton.current = true; setActions(true); }} />
      ) : null}
      {actions && canAct ? (
        <OpponentActions room={room} seat={player.seat} name={shownName}
                         onClose={() => {
                           setActions(false);
                           // focus goes back to the seat's button only when it opened the options
                           if (openedByButton.current) optionsButton.current?.focus();
                           openedByButton.current = false;
                         }} />
      ) : null}
      <div className="opp-name">
        {/* the phone pill carries the team as a dot and the turn as a gold
            fill ending in "…" */}
        <span className={`seat-dot t${player.team}`} aria-hidden="true" />
        {/* the crown alone marks the banker; its label says so in words */}
        {player.is_banker ? (
          <span className="banker-crown" role="img" aria-label={bankerText(player, you)}>👑</span>
        ) : null}
        {/* a watcher's table carries no looks, so its seats keep their names alone */}
        {!companions || readOnly || player.is_bot || player.left ? null : (
          <span className="opp-portrait" aria-hidden="true"><Portrait look={player.look} size={20} /></span>
        )}
        {/* a seat whose owner left is the bot's now: "Bot (Alice left)" is its name */}
        <span className={`opp-name-text${player.left ? " left-tag" : ""}`}>{player.left ? status : shownName}</span>
        {/* always drawn, so the label's width never changes with the turn */}
        <span className={`turn-dots${onTurn && actionPhase ? " shown" : ""}`} aria-hidden="true">…</span>
        <TimerRing left={moveClock.left} end={moveClock.end} total={MOVE_SECS} thin />
        {player.is_bot ? <span className="bot-tag">{t("table.botTag")}</span> : null}
        {hasPassed ? <span className="ready-tag">{t("table.readyTag")}</span> : null}
        {player.away && player.connected ? <span className="away-tag">{t("table.awayTag")}</span> : null}
        {/* the phone pill keeps the count whole and drops the words before it
            (they stay for screen readers) */}
        {status !== null && !player.left ? (
          countdown ? (
            <span className="off-tag counting"><span className="off-lead">{countdown.lead}</span>{countdown.count}</span>
          ) : <span className="off-tag">{status}</span>
        ) : null}
      </div>
      <div className="opp-cards">
        <div className="back-stack">
          {Array.from({ length: backs }, (_, i) => (
            <Card key={i} className="stacked" />
          ))}
        </div>
        <span className="card-count">{player.cards_left}</span>
      </div>
      {onTurn && actionPhase && botControlled ? (
        <BotThinking key={`${room}:${phase}:${player.cards_left}`} phase={phase as "bury" | "play"} />
      ) : null}
      {onTurn && actionPhase && !botControlled ? <div className="their-turn">{t("table.theirTurn")}</div> : null}
    </div>
  );
});

/** Haptic ticks on the moments that matter (no-ops outside the iOS app):
 *  your turn arriving, a declare option appearing and your team taking the
 *  round, or the whole game (a heavier pattern of its own). Each fires on the
 *  transition, never on a repeat state; a won trick
 *  is shown, not felt, since it comes about 25 times a round. */
function useTableHaptics(state: GameState) {
  const turn = isYourTurnCue(state);
  const canDeclare = (state.phase === "deal" || state.phase === "declare") && state.declare_options.length > 0;
  const myTeam = state.players.find((p) => p.seat === state.you)?.team ?? null;
  const prev = useRef({ turn, canDeclare });
  useEffect(() => {
    if (turn && !prev.current.turn) haptic("turn");
    if (canDeclare && !prev.current.canDeclare) haptic("declare");
    prev.current = { turn, canDeclare };
  }, [turn, canDeclare]);
  // every server state is a fresh object, so the round's arrival is the
  // transition from no result to one, not a change of identity
  const wonRound = state.round_result !== null && myTeam !== null && state.round_result.winner_team === myTeam;
  const hadResult = state.round_result !== null;
  const wonGame = wonRound && state.round_result?.point_scored === true;
  const prevResult = useRef(hadResult);
  useEffect(() => {
    if (hadResult && !prevResult.current && wonRound) haptic(wonGame ? "game" : "won");
    prevResult.current = hadResult;
  }, [hadResult, wonRound, wonGame]);
}

/** The joins still outstanding at each room, once told, so a remount of the
 *  table (How to play and back) tells none of them again. A join that is no
 *  longer listed is forgotten, so the same join later is news. */
const toldJoins = new Map<string, Set<string>>();

/** An open-table newcomer is told once, as a toast: "Alice joins next trick"
 *  before the handover, "Alice joins next round" when seated at the round
 *  end. The newcomer itself is not told. */
function useJoinToasts(state: GameState) {
  const lines = (state.joining ?? []).filter((j) => j.seat !== state.you && !state.joining_you);
  const keys = lines.map((j) => `${j.seat}:${j.when}:${j.name}`);
  useEffect(() => {
    const told = toldJoins.get(state.room) ?? new Set<string>();
    toldJoins.set(state.room, new Set(keys));
    lines.forEach((j, i) => {
      if (told.has(keys[i])) return;
      showToast(t(j.when === "round" ? "table.joinsNextRound" : "table.joinsNextTrick", { name: j.name }), { info: true, dot: (j.seat % 2) as 0 | 1 });
    });
    // told on a new key only; the lines are read with it
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.room, keys.join("|")]);
}

/** The decision whose clock is running, kept across a remount of the
 *  table (opening How to play and coming back is the same decision). */
let openTurn: { key: string; clock: TurnClock; watched: boolean } | null = null;

/** The joining pill's Leave: the seat is not yours until this trick ends,
 *  but leaving still costs what leaving the joined round costs, so it asks
 *  through the leave sheet like every other leave. */
function JoinPillLeave({ ranked, guest }: { ranked: boolean; guest: boolean }) {
  const t = useT();
  const [asking, setAsking] = useState(false);
  return (
    <>
      <button className="btn join-leave" onClick={() => setAsking(true)}>{t("common.leave")}</button>
      {asking ? (
        <LeaveSheet context={{ kind: "game", ranked, guest }}
                    onStay={() => setAsking(false)}
                    onLeave={() => { rounds.left(); conn.send({ type: "table_leave" }); setAsking(false); }} />
      ) : null}
    </>
  );
}

/** The id of the newest line in a chat log; 0 for an empty one. */
const lastChatId = (log: readonly ChatMsg[]) => log.reduce((m, l) => Math.max(m, l.id), 0);

const PlayerClock = createContext<ReturnType<typeof useMoveClockSample>>({ left: null, end: null });

/** One clock survives phase changes; only its visual consumers subscribe to ticks. */
function PlayerClockScope({ state, children }: { state: GameState; children: ReactNode }) {
  const me = state.players.find((p) => p.seat === state.you);
  const clock = useMoveClockSample(me?.turn_deadline, state);
  return <PlayerClock.Provider value={clock}>{children}</PlayerClock.Provider>;
}

function PlayerTimerRing() {
  return <TimerRing {...useContext(PlayerClock)} total={MOVE_SECS} />;
}

function ClockedActionBar({ children, label }: { children: ReactNode; label: string }) {
  const { left: clock } = useContext(PlayerClock);
  return <div data-declare-label={label} className={`action-bar${clock !== null && clock <= LOW_SECS ? " clock-low" : ""}`}>{children}</div>;
}

function ClockedRoundEnd(props: Omit<ComponentProps<typeof RoundEndModal>, "clock" | "clockEnd">) {
  const sample = useContext(PlayerClock);
  return <RoundEndModal {...props} clock={sample.left} clockEnd={sample.end} />;
}

export default function Table({ state }: { state: GameState }) {
  return <PlayerClockScope state={state}><TableContent state={state} /></PlayerClockScope>;
}

// Timers and covering bots can change the hand without a local send.
function sameSelectionContext(before: GameState, after: GameState): boolean {
  if (before.room !== after.room || before.you !== after.you || before.phase !== after.phase) return false;
  if (before.hand.length !== after.hand.length) return false;
  const cards = new Map(before.hand.map((c) => [c.id, c.code]));
  return after.hand.every((c) => cards.get(c.id) === c.code);
}

function TableContent({ state }: { state: GameState }) {
  const t = useT();
  // The last state without a result, and the socket that delivered it (as
  // App noted on arrival, never the socket open at render time). A result
  // delivered by that same socket arrived live and may celebrate, and the
  // round end reads the levels the round was played at from it. A table
  // opened onto a finished round, or a reconnect onto one (a new socket),
  // draws it settled from the result alone.
  const receipt = receiptOf(state);
  const lastLive = useRef<{ receipt: Receipt; levels: [string, string] } | null>(null);
  if (state.round_result === null) lastLive.current = receipt ? { receipt, levels: state.levels } : null;
  const liveHere = lastLive.current !== null && sameSocket(lastLive.current.receipt, receipt);
  const board = useBoard();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [shownLastTrick, setShownLastTrick] = useState<LastTrick | null>(null);
  // Hidden debug overlay — only reachable when localStorage["shengji.debug"]
  // holds the server's SHENGJI_DEBUG_TOKEN (set manually via the devtools
  // console); toggled with the "x" key. See XrayPanel.tsx.
  const [xrayOpen, setXrayOpen] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  // a table on this device or over the local network has no chat: the
  // nearby link carries no joiner's line, so a chat box there would drop them
  const offlineTable = useOffline();
  const nearbyTable = useNearbySession();
  const chatHere = !offlineTable && !nearbyTable && state.players.filter((p) => !p.is_bot).length > 1;
  // Seed from the connection's buffer: scrollback for a joiner arrives before
  // this component exists, so subscribing alone loses it.
  const [chat, setChat] = useState<ChatMsg[]>(() => conn.chatHistory() as ChatMsg[]);
  // the companion moves the other seats' people share, the latest of each seat
  const [shared, setShared] = useState<SharedMoves>({});
  useEffect(() => {
    let n = 0;
    return conn.subscribe((msg: ServerMsg) => {
      if (msg.type !== "companion" || typeof msg.seat !== "number") return;
      n += 1;
      const m = msg.act === "home" ? { act: "home" as const, x: msg.x, y: msg.y, n } : { act: "special" as const, n };
      setShared((s) => ({ ...s, [msg.seat]: m }));
    });
  }, []);
  useEffect(() => conn.subscribe((msg: ServerMsg) => {
    // chat and chat_history both mutate the log; read it back from the
    // connection rather than reconstructing it here.
    if (msg.type !== "chat" && msg.type !== "chat_history") return;
    setChat(() => conn.chatHistory() as ChatMsg[]);
  }), []);
  // Unread is what someone else wrote after the last line seen, as the
  // panel's chat row counts it: system lines (joined, left, reconnected),
  // your own lines and a reconnect's replayed scrollback never count.
  const [seenId, setSeenId] = useState(() => lastChatId(chat));
  useEffect(() => { if (chatOpen) setSeenId(lastChatId(chat)); }, [chatOpen, chat]);
  const unread = chatOpen ? 0
    : chat.filter((m) => m.id > seenId && m.seat !== -1 && m.seat !== state.you).length;
  // the server marks the seats this viewer blocked, in this game and every later one
  useEffect(() => syncBlocked(state.room, state.players), [state.room, state.players]);
  const [prevState, setPrevState] = useState(state);
  const handRects = useRef<HandRects>(new Map());

  // Only a frame from the current socket can settle a send or allow a
  // retry. A hand or turn change clears the whole pick, including cards
  // returned by a failed throw. A refusal or second loss keeps the pick.
  const currentFrame = () => !receipt || receipt.generation === conn.generation;
  const [pending, setPending] = useState<{
    kind: "play" | "bury"; cardIds: number[]; handKey: string; turn: number | null;
    generation: number; resent: boolean;
  } | null>(null);
  // Card handles are local to a seat and can be reused in a new deal.
  const handKey = JSON.stringify([state.room, state.you, state.phase, state.hand.map((c) => [c.id, c.code])]);
  // your own plays so far in this browser; the first few get the coach
  const [plays, setPlays] = useState(playsMade);
  useEffect(() => {
    if (!pending || !currentFrame()) return;
    if (handKey !== pending.handKey || state.turn !== pending.turn) {
      // Only a state on the connection the play went out on proves it was
      // yours: across a reconnect the seat's bot may have moved instead.
      const sameLink = conn.generation === pending.generation;
      if (pending.kind === "play" && sameLink && isNewcomer(plays)) setPlays(recordPlay());
      setPending(null);
      setSelected(new Set());
    } else if (conn.generation !== pending.generation) {
      const inHand = new Set(state.hand.map((c) => c.id));
      const again = !pending.resent && state.turn === state.you && !state.joining_you
        && state.phase === pending.kind && pending.cardIds.every((id) => inHand.has(id))
        && conn.send({ type: pending.kind, card_ids: pending.cardIds });
      setPending(again ? { ...pending, generation: conn.generation, resent: true } : null);
    }
    // settles on each new state, so a re-render of the same state is no answer
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state]);
  // the turn telemetry reads the send in flight when a turn ends or an error comes
  const pendingRef = useRef(pending);
  pendingRef.current = pending;
  const turnRef = useRef<TurnClock | null>(null);
  useEffect(() => conn.subscribe((msg: ServerMsg) => {
    if (msg.type !== "error") return;
    if (pendingRef.current !== null && turnRef.current !== null) {
      turnRef.current.refused += 1;
      telemetry.notice("illegal_play", "table");
    }
    setPending(null);
  }), []);
  const [status, setStatus] = useState<ConnStatus>(conn.status);
  useEffect(() => conn.subscribeStatus(setStatus), []);
  const online = status === "open" && currentFrame();
  // What Play or Bury says while its send is unanswered: the cards stay put
  // until the server's state moves them, and a dropped connection says so
  // instead of waiting silently.
  // At a nearby table a move's answer can take a moment over the radio: Play
  // says Sending… only once the answer is SENDING_AFTER_MS late, and the
  // link's own state (the pill, the dot) says when it has really stalled.
  const [late, setLate] = useState(false);
  useEffect(() => {
    setLate(false);
    if (pending === null || !NEARBY_SESSION) return;
    const timer = window.setTimeout(() => setLate(true), SENDING_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [pending]);
  const pendingLabel = pending === null ? null : !online ? t("table.reconnecting")
    : NEARBY_SESSION && !late ? null : t("table.sending");
  const sendAction = (msg: { type: "play" | "bury"; card_ids: number[] }) => {
    if (!currentFrame() || !conn.send(msg)) return;
    setPending({ kind: msg.type, cardIds: msg.card_ids, handKey, turn: state.turn,
                 generation: conn.generation, resent: false });
  };

  // Linger only on an empty table. A lead or declaration needs the same space immediately.
  if (prevState !== state) {
    setPrevState(state);
    if (selected.size && !sameSelectionContext(prevState, state)) setSelected(new Set());
    if (state.room !== prevState.room || !state.last_trick || state.trick?.plays.length
        || (state.phase !== "play" && state.phase !== "round_end")) {
      if (shownLastTrick) setShownLastTrick(null);
    } else if (prevState.trick?.plays.length) {
      const finished = state.tricks_done !== undefined && prevState.tricks_done !== undefined
        ? state.tricks_done > prevState.tricks_done
        : JSON.stringify(prevState.last_trick) !== JSON.stringify(state.last_trick);
      if (finished) setShownLastTrick(state.last_trick);
    }
  }

  useEffect(() => {
    if (shownLastTrick === null) return;
    const timer = window.setTimeout(() => setShownLastTrick(null), LAST_TRICK_MS);
    return () => window.clearTimeout(timer);
  }, [shownLastTrick]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "x" && e.key !== "X") return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
      if (!localStorage.getItem("shengji.debug")) return; // hidden unless token set
      setXrayOpen((open) => !open);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const me = state.players.find((p) => p.seat === state.you) ?? null;
  const opponents = state.players.filter((p) => p.seat !== state.you);
  // a newcomer waiting for the handover watches its seat: the bot plays it
  const watching = state.joining_you === true;
  const myTurn = state.turn === state.you && !watching;
  const iAmBanker = me?.is_banker ?? false;

  const selectable = !watching &&
    ((state.phase === "bury" && iAmBanker) || state.phase === "play");

  const lead = state.phase === "play" ? leadToFollow(state.trick, state.you) : null;

  useTableHaptics(state);
  useReviewPrompt(state, liveHere);
  const away = me?.away ?? false;
  // a bot holds your seat: one pill, and any tap or key counts as back; while
  // the socket is down the connection pill says Reconnecting in its place
  const held = away && !watching && online;
  const back = useAnyTapIsBack(held, () => conn.send({ type: "im_back" }));

  const [lastOpen, setLastOpen] = useState(false);
  const lastButton = useRef<HTMLButtonElement>(null);
  const closeLast = useCallback(() => setLastOpen(false), []);
  useEffect(() => { if (state.phase !== "play") setLastOpen(false); }, [state.phase]);

  // A tap on a Play that cannot go yet says why, once, above the hand.
  const [hint, setHint] = useState<{ text: string; n: number } | null>(null);
  useEffect(() => {
    if (!hint) return;
    const t = window.setTimeout(() => setHint(null), HINT_MS);
    return () => window.clearTimeout(t);
  }, [hint]);
  useEffect(() => { setHint(null); }, [selected, state.turn, state.phase]);

  // A newcomer's turn says what to tap, lights the cards that follow the
  // lead, and after NUDGE_MS with nothing chosen nudges once more.
  // The switch in the menu pins the coach on or off; untouched, it follows
  // the newcomer count and the account's rounds. Flipping it says so in a toast.
  const coachSwitch = useCoachSetting();
  const newAccount = useAccountNewcomer();
  useEffect(() => subscribeCoach((s) => {
    telemetry.tap(s === "on" ? "coach_on" : "coach_off");
    showToast(s === "on" ? t("table.coachOn") : t("table.coachOff"), { info: true });
  }), [t]);
  useJoinToasts(state);
  // One decision for all teaching text at the table: the coach's cues and
  // the declare and bury help. A refused tap's reason is feedback, not
  // teaching, and shows either way.
  const coachOn = coachShows(coachSwitch, plays, newAccount);
  const coach = state.phase === "play" && myTurn && pending === null && coachOn
    ? coachFor(state.hand, lead, state.trump)
    : null;
  const coaching = coach !== null;

  // One of your decisions, from the state that hands it to you to the state
  // that moves past it. The key advances when a play lands or a new trick
  // starts (the trick's leader and size, your hand's size), so a last
  // follower who wins and leads at once closes one decision and opens the
  // next, while a broadcast that changes neither is the same decision. It
  // ends as yours when this socket's own send was in flight, else the bot's
  // (away) or the move timer's. Leaving the table is no transition: the
  // open clock is kept for a remount and never reported as a finished turn.
  useScreen("table");
  const turnActive = !watching &&
    ((state.phase === "bury" && iAmBanker) || (state.phase === "play" && myTurn));
  const decisionKey = turnActive
    ? `${state.room}:${state.phase}:${state.trick?.leader ?? "-"}:${state.trick?.plays.length ?? 0}:${state.hand.length}`
    : null;
  useEffect(() => {
    const open = openTurn;
    if (open !== null && open.key !== decisionKey) {
      openTurn = null;
      turnRef.current = null;
      // seen ending only if this mount watched it: a turn that ended while
      // the table was not shown has no observed outcome and is dropped
      if (open.watched) {
        // the settle effect has not re-rendered yet, so pendingRef still
        // holds the send (if any) that this state answered
        const sent = pendingRef.current;
        const mine = sent !== null && sent.generation === conn.generation;
        telemetry.turnDone(open.clock.finish(mine ? "you" : me?.away ? "bot" : "timer"));
      }
    }
    if (decisionKey === null) return;
    if (openTurn === null) {
      const phase = state.phase === "bury" ? "bury" : "play";
      openTurn = {
        key: decisionKey, watched: true,
        clock: new TurnClock(phase, phase === "bury" ? 8 : lead ? lead.length : 0,
                             lead ? leadKind(lead) : undefined, coaching, nextTurnNumber()),
      };
    }
    openTurn.watched = true;
    turnRef.current = openTurn.clock;
    // the decision is its key; the rest is read when it opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [decisionKey]);
  useEffect(() => () => {
    // unmounting: keep the clock for a remount, but this mount no longer sees it end
    if (openTurn !== null) openTurn.watched = false;
    turnRef.current = null;
  }, []);
  const nothingChosen = selected.size === 0;
  const [nudge, setNudge] = useState(false);
  useEffect(() => {
    setNudge(false);
    if (!coaching || !nothingChosen) return;
    const t = window.setTimeout(() => setNudge(true), NUDGE_MS);
    return () => window.clearTimeout(t);
  }, [coaching, nothingChosen, state.turn, handKey]);

  // In a first game, an idle bury or play gets the bot's choice selected.
  const { hinted, touched } = useFirstGameHint({
    state, decisionKey, selectedCount: selected.size, pending: pending !== null,
    coachOff: coachSwitch === "off", plays, select: (ids) => setSelected(new Set(ids)),
  });

  // Stable identity so memoized hand cards skip re-rendering (see Hand).
  const toggle = useCallback((id: number) => {
    haptic("select");
    touched();
    turnRef.current?.select();
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, [touched]);

  // Selected ids in hand (sorted) order.
  const selectedIds = state.hand.filter((c) => selected.has(c.id)).map((c) => c.id);

  const showingLast = shownLastTrick !== null;
  const trickToShow = showingLast
    ? shownLastTrick
    : state.phase === "play" || state.phase === "round_end"
      ? state.trick
      : null;
  const declaration =
    state.phase === "deal" || state.phase === "declare" || state.phase === "bury"
      ? state.current_declaration
      : null;
  // how many cards your own slot of the cross holds, so the phone row's
  // crown can stand clear of them and of their LEAD / WINS tags
  const mySlotCards = trickToShow?.plays.find((p) => p.seat === state.you)?.cards.length
    ?? (declaration?.seat === state.you ? declaration.cards.length : 0);

  let actionBar: ReactNode = null;
  // the hand line's parts that the phase sets: why Play waits, and the
  // phase's help while the coach is on
  let blocked: string | null = null;
  let phaseHelp: string | null = null;
  if (watching) {
    actionBar = null;
  } else if (state.phase === "deal" || state.phase === "declare") {
    // A stronger call can arrive while this pass is in flight.
    const seenCall = state.current_declaration?.cards.join(" ") ?? "";
    const iPassed = state.passed.includes(state.you);
    if (coachOn) phaseHelp = declareHelp(state);
    actionBar = (
      <>
        {state.phase === "declare" && !iPassed ? <CountdownRing seconds={state.declare_deadline} stamp={state} total={DECLARE_WINDOW_SECS} /> : null}
        {state.declare_options.map((ids) => (
          <button
            key={ids.join("-")}
            className="btn gold"
            disabled={!online}
            {...tapHandlers(() => currentFrame() && conn.send({ type: "declare", card_ids: ids }))}
          >
            {declareLabel(ids, state.hand)}
          </button>
        ))}
        {state.phase === "declare" ? (
          <button
            className="btn"
            disabled={iPassed || !online}
            {...tapHandlers(() => currentFrame() && conn.send({ type: "pass_declare", seen_call: seenCall }))}
          >
            {iPassed ? t("table.passed") : t("table.pass")}
          </button>
        ) : null}
      </>
    );
  } else if (state.phase === "bury" && iAmBanker) {
    if (coachOn) phaseHelp = buryHelp();
    actionBar = (
      <>
      <PlayerTimerRing />
      {/* drawn at full contrast, its fill the count's share of 8 */}
      <button
        className="btn primary bury-btn"
        style={{ "--bury-fill": `${(Math.min(selectedIds.length, 8) / 8) * 100}%` } as CSSProperties}
        disabled={selectedIds.length !== 8 || pending !== null || !online}
        aria-busy={pending !== null || undefined}
        onClick={() => sendAction({ type: "bury", card_ids: selectedIds })}
      >
        {pendingLabel ?? t("table.bury", { n: selectedIds.length })}
      </button>
      {/* the points are teaching, like the phase's help: shown only with the coach */}
      {coachOn ? <span className="bury-points" role="status">{buryPointsText(state.hand, selected)}</span> : null}
      </>
    );
  } else if (state.phase === "play" && myTurn) {
    const choosing = selectedIds.length === 0 && pending === null;
    // following, a play is exactly as many cards as the lead
    const need = lead ? lead.length : null;
    const countWrong = need !== null && selectedIds.length !== need;
    // the right count but too few of the led suit: Play waits and says why
    const offSuit = lead !== null && !countWrong
      && followsSuit(state.hand, selectedIds, lead, state.trump) === false;
    const playLabel = selectedIds.length === 0
      ? t("table.play")
      : need !== null && need > 1 ? t("table.playOf", { n: selectedIds.length, count: need }) : t("table.playN", { n: selectedIds.length });
    const playDisabled = selectedIds.length === 0 || countWrong || offSuit || pending !== null || !online;
    // a disabled button takes no taps, so its wrapper hears them and explains
    const whyNot = () => {
      if (!playDisabled || pending !== null || !online) return;
      const text = lead ? followHint(lead, state.trump) : t("table.chooseLead");
      if (turnRef.current) turnRef.current.disabledTaps += 1;
      telemetry.notice(lead ? "follow_hint" : "lead_hint", "table");
      setHint((h) => ({ text, n: (h?.n ?? 0) + 1 }));
      haptic("error");
    };
    if (offSuit && lead) blocked = followHint(lead, state.trump);
    actionBar = (
      <>
        <PlayerTimerRing />
        <span className="play-wrap" onClick={whyNot}>
          <button
            className={`btn primary${choosing ? " your-turn" : ""}`}
            disabled={playDisabled}
            aria-busy={pending !== null || undefined}
            onClick={() => sendAction({ type: "play", card_ids: selectedIds })}
          >
            {/* a phone shows "Your turn" on Play until you choose a card */}
            <span className="play-text">{pendingLabel ?? playLabel}</span>
            <span className="your-turn-text">{t("table.yourTurn")}</span>
          </button>
        </span>
        <button
          className="btn subtle"
          disabled={selectedIds.length === 0 || pending !== null}
          onClick={() => { touched(); setSelected(new Set()); }}
        >
          {t("table.clear")}
        </button>
      </>
    );
  }

  return (
    <div className={`table-screen phase-${state.phase}${showingLast ? " showing-last" : ""}${isYourTurnCue(state) ? " my-turn" : ""}`} {...boardProps(board)}>
      <Hud state={state} />
      <PopLayer />
      <div className="felt">
        {board.drawn.kind === "art" ? <Suspense fallback={null}><TableBoard board={board} state={state} /></Suspense> : null}
        <TableCompanions state={state} shared={shared} onShare={(m) => conn.send(m)} />
        {opponents.map((p) => seatPanel(p, state))}

        {state.phase === "play" && state.last_trick ? (
          <button ref={lastButton} className="btn subtle last-trick-btn" aria-expanded={lastOpen}
                  onClick={() => setLastOpen((o) => !o)}>
            {t("table.lastTrick")}
          </button>
        ) : null}
        {lastOpen && state.last_trick ? (
          <LastTrickPanel state={state} trick={state.last_trick} opener={lastButton} onClose={closeLast} />
        ) : null}

        <TrickArea
          state={state}
          trick={trickToShow}
          winner={showingLast && shownLastTrick ? shownLastTrick.winner : null}
          declaration={showingLast ? null : declaration}
          handRects={handRects}
          sweepAfterMs={showingLast ? SWEEP_AFTER_MS : null}
        />

        <div className="you-area">
          {/* your name and your controls; a phone centres them as one row */}
          <div className="you-row" style={{ "--my-slot-n": mySlotCards } as CSSProperties}>
          <div className={`you-tagline team${me?.team ?? 0}${myTurn ? " on-turn" : ""}`}>
            {iAmBanker && me ? (
              <span className="banker-crown" role="img" aria-label={bankerText(me, state.you)}>👑</span>
            ) : null}
            <span className="you-name">{me?.name ?? t("common.you")}</span>
            {myTurn ? <span className="your-turn-tag">{t("table.yourTurnTag")}</span> : null}
            {state.phase === "declare" && state.passed.includes(state.you) ? (
              <span className="ready-tag">{t("table.readyTag")}</span>
            ) : null}
          </div>
          <ClockedActionBar label={t("table.declarePill")}>{actionBar}</ClockedActionBar>
          </div>
          {/* the one line between the trick and your hand */}
          <HandLine parts={{ reason: hint?.text ?? blocked, help: phaseHelp, coach: coach && nothingChosen ? coach.text : null }}
                    tap={hint?.n ?? 0} nudge={nudge} />
          <Hand hand={shownHand(state)} selected={selected} selectable={selectable} onToggle={toggle}
                rects={handRects} lit={hinted ?? coach?.follow ?? null} hinted={hinted !== null} />
        </div>
      </div>

      {state.phase === "round_end" && state.round_result ? (
        <ClockedRoundEnd state={state} result={state.round_result} live={liveHere}
                       before={liveHere ? lastLive.current!.levels : null} />
      ) : null}

      {xrayOpen ? (
        <Suspense fallback={null}>
          <XrayPanel state={state} onClose={() => setXrayOpen(false)} />
        </Suspense>
      ) : null}
      {chatHere && (
        <button className="chat-launch" onClick={() => setChatOpen((o) => !o)} aria-label={t("table.chat")}>
          <LineIcon name="chat" />{unread > 0 && <span className="chat-badge">{unread}</span>}
        </button>
      )}
      <ChatBubbles state={state} open={chatOpen} onOpen={() => setChatOpen(true)} />
      {chatHere ? (
        <ChatPanel messages={chat} you={state.you} open={chatOpen}
                   lookOf={(seat) => state.players.find((p) => p.seat === seat)?.look}
                   onClose={() => setChatOpen(false)} />
      ) : null}
      {watching ? (
        <div className="away-pill join-pill" role="status">
          <span className="away-pill-text">
            <b>{t("table.joiningAfterTrick")}</b>
          </span>
          <JoinPillLeave ranked={!!state.matched} guest={state.guest === true} />
        </div>
      ) : null}
      {held ? <SeatHeldPill onBack={back} /> : null}
      <Toast place="table" />
    </div>
  );
}
