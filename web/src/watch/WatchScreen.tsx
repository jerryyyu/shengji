import { Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { GameState, HandCard, LastTrick, RoundResult } from "../protocol";
import { buildReplay } from "../replay/reducer";
import type { Replay, RoundEndRecord } from "../replay/reducer";
import Card from "../components/Card";
import Hand from "../components/Hand";
import type { HandRects } from "../components/Hand";
import TrickArea from "../components/TrickArea";
import RoundEndModal from "../components/RoundEndModal";
import { OpponentPanel } from "../components/Table";
import { TrumpChip } from "../components/Hud";
import { displayName, t, useT } from "../i18n";
import { EASE, canAnimate, prefersReducedMotion, TURN_MS } from "../motion";
import { trapTab } from "../queue/Sheet";
import { queue } from "../queue/store";
import { codes } from "../codeJoin";
import { rounds } from "../roundTelemetry";
import { tapHandlers } from "../tap";
import { showToast } from "../toast";
import { fetchWatch, followWatch, leaveWatch, nextWatchSession } from "./api";
import type { WatchDoc, WatchFetch } from "./api";
import {
  ALL_HANDS, backTrick, beatMs, beatsOf, forwardTrick, handAt, liftedIds, nextSpeed, savePanel, saveSpeed, savedPanel, savedSpeed, tabOrder,
} from "./playback";
import type { Beat, Speed } from "./playback";
import { FOLLOW_MS } from "./follow";
import Levels from "./Levels";
import { Icon, Transport } from "./Transport";
import WatchPanel from "./WatchPanel";
import { ICON } from "./icons";
import { watch } from "./store";
import { watchUsage } from "./usage";
import type { WatchBy } from "../telemetry";
import TableCompanions, { CHEER_POINTS } from "../companion/TableCompanions";
import { boardProps } from "../boards/tokens";
import { useBoard, useDressed } from "../boards/use";
import { TableBoard } from "../components/tableParts";
import { PopLayer, usePopLayer } from "../popLayer";
import "./watch.css";


export { FOLLOW_MS };
/** The round-end card stays at least this long before the next round plays. */
export const CARD_HOLD_MS = 5000;
/** How long the table takes to turn to another player. */
export { TURN_MS };
/** A read that failed (refused, a server error, no network) is tried once
 *  more after this. */
export const RETRY_MS = 1500;

const noToggle = () => {};

function cardList(v: unknown): string[] | null {
  return Array.isArray(v) && v.every((c) => typeof c === "string") ? (v as string[]) : null;
}

/** One mount's watch reads: its Watch session, whether a read is on its way
 *  (`busy`) or a pick, its retry included, is under way (`picking`: no follow
 *  is sent meanwhile), a pick held for the read on its way (`waiting`),
 *  whether Next was asked again meanwhile (`more`), and the retry's timer.
 *  `dead` once the mount is gone. */
interface Run {
  dead: boolean;
  session: number;
  busy: boolean;
  picking: boolean;
  waiting: (() => void) | null;
  more: boolean;
  retry: number | null;
}

export interface Loaded {
  doc: WatchDoc;
  replay: Replay;
  beats: Beat[];
  buried: string[] | null;
}

/** A replay names only the players the leaderboard shows; the server sends
 *  everyone else as "Player 1" to "Player 4" by seat, and each of those is
 *  read here in the viewer's language. Real names and bots' names pass. */
function bySeat(doc: WatchDoc): WatchDoc {
  if (!doc.rerun || !doc.events) return doc;
  const read = (name: unknown, seat: number) =>
    name === `Player ${seat + 1}` ? t("watch.player", { n: seat + 1 }) : name;
  return {
    ...doc,
    players: (doc.players ?? []).map((name, seat) => String(read(name, seat))),
    events: doc.events.map((e) => (e.e !== "round_start" || !Array.isArray(e.players) ? e
      : { ...e, players: (e.players as { seat: number; name?: string }[]).map((p) => ({ ...p, name: read(p.name, p.seat) })) })),
  };
}

export function load(raw: WatchDoc): Loaded | null {
  const doc = bySeat(raw);
  if (!doc.events || doc.round === undefined) return null;
  const replay = buildReplay({ game_id: "", round: doc.round, seat: doc.seat ?? 0,
                               players: doc.players ?? [], finished: true, events: doc.events });
  if (!replay.complete) return null;
  const buried = cardList(doc.events.find((e) => e.e === "bury")?.cards);
  return { doc, replay, beats: beatsOf(replay, buried), buried };
}

/** The last finished trick before `frame`, for the round end's Details. */
function lastTrickOf(replay: Replay, frame: number): LastTrick | null {
  for (let i = frame; i >= 0; i--) {
    const f = replay.frames[i];
    if (f.trick && f.winner !== null && f.trick.plays.length === 4) {
      return { leader: f.trick.leader, plays: f.trick.plays, winner: f.winner, points: f.trickPoints ?? 0 };
    }
  }
  return null;
}

/** The table as `seat` would have seen it on this beat, read-only: every
 *  hand is known, so any seat can be the one at the bottom. */
export function watchState(loaded: Loaded, beat: Beat, seat: number, hand: HandCard[]): GameState {
  const { replay, doc } = loaded;
  const { setup } = replay;
  const frame = replay.frames[beat.frame];
  return {
    type: "state", room: "", you: seat,
    phase: beat.kind === "end" ? "round_end" : beat.kind === "bury" || beat.kind === "buryLift" ? "bury" : "play",
    players: setup.players.map((p) => ({
      seat: p.seat, name: p.name, is_bot: p.is_bot, look: p.is_bot ? null : p.look ?? null, connected: true,
      team: (p.seat % 2) as 0 | 1, cards_left: (frame.hands[p.seat] ?? []).length || frame.cardsLeft[p.seat],
      is_banker: setup.banker === p.seat, takeover_in: null,
      controller: p.is_bot ? "bot" : "human", reserved_for: null, reserved_secs: null,
    })),
    hand,
    levels: setup.levels,
    games_won: [0, 0],
    banker: setup.banker,
    trump: setup.trumpSuit ? { suit: setup.trumpSuit, rank: setup.trumpRank, declarer: null } : null,
    // no seat is waited on: the next play's lift says who is about to play
    turn: null,
    declare_options: [], current_declaration: null, passed: [],
    trick: frame.kind === "play" || frame.kind === "end" ? frame.trick : null,
    last_trick: lastTrickOf(replay, beat.frame),
    attacker_points: frame.attackerPoints,
    kitty_count: 8,
    round_result: beat.kind === "end" && frame.result ? asResult(frame.result, loaded.buried) : null, message: null, notice: null,
    matched: doc.mode === "ranked",
  };
}

function asResult(end: RoundEndRecord, buried: string[] | null): RoundResult {
  return {
    attacker_points: end.attacker_points, kitty_points: end.kitty_points,
    kitty_cards: cardList(end.kitty) ?? buried ?? [], winner_team: end.winner_team,
    level_change: end.level_change, next_banker: end.next_banker, new_levels: end.new_levels,
    games_won: end.games_won, point_scored: end.point_scored, game_over: end.game_over,
  };
}

/** Cards and seats travel to their new places when the table turns to
 *  another player (a fade under Reduce Motion). */
function useTurn(root: React.RefObject<HTMLDivElement | null>, seat: number) {
  const boxes = useRef(new Map<string, DOMRect>());
  const last = useRef(seat);
  useLayoutEffect(() => {
    const el = root.current;
    if (!el) return;
    const items = [...el.querySelectorAll<HTMLElement>(".trick-play[data-play], .opponent[data-seat]")];
    const keyOf = (n: HTMLElement) => (n.dataset.play ? `p${n.dataset.play}` : `o${n.dataset.seat}`);
    if (last.current !== seat) {
      last.current = seat;
      if (prefersReducedMotion()) {
        el.animate?.([{ opacity: 0.2 }, { opacity: 1 }], { duration: 200 });
      } else {
        for (const n of items) {
          const before = boxes.current.get(keyOf(n));
          if (!before || !canAnimate(n)) continue;
          const now = n.getBoundingClientRect();
          const dx = before.left - now.left;
          const dy = before.top - now.top;
          if (Math.abs(dx) < 1 && Math.abs(dy) < 1) continue;
          // a played card rests by `translate` and a nameplate by `transform`: each slides by the other
          n.animate(n.dataset.play ? [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }]
            : [{ translate: `${dx}px ${dy}px` }, { translate: "none" }], { duration: TURN_MS, easing: EASE.outExpo });
        }
      }
    }
    boxes.current = new Map(items.map((n) => [keyOf(n), n.getBoundingClientRect()]));
  });
}

function KittyPeek({ cards, onClose }: { cards: string[]; onClose: () => void }) {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => { close.current?.focus({ preventScroll: true }); }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (box.current) trapTab(e, box.current);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div ref={box} className="watch-kitty-peek" role="dialog" aria-modal="true" aria-label={t("watch.kitty")} onClick={onClose}>
      <div className="watch-kitty-cards" onClick={(e) => e.stopPropagation()}>
        {cards.map((code, i) => <Card key={i} code={code} />)}
        <button ref={close} type="button" className="last-trick-close" {...tapHandlers(onClose)} aria-label={t("watch.closeKitty")}>×</button>
      </div>
    </div>
  );
}

/** Watching a table, one round behind: the table drawn from the seat whose
 *  tab is selected, four tabs, that player's hand, and the round end. */
export default function WatchScreen({ mode, ladder }: {
  mode: "ranked" | "casual";
  ladder?: { round: Loaded; trick?: number; leave: () => void; advance: () => void };
}) {
  const t = useT();
  const [loaded, setLoaded] = useState<Loaded | null>(ladder?.round ?? null);
  // the table drawn, for reads that answer after the render that sent them
  const loadedRef = useRef<Loaded | null>(null);
  loadedRef.current = loaded;
  const [none, setNone] = useState(false);
  // a shared link names the trick its replay opens on
  const [at, setAt] = useState(() => Math.max(0, ladder?.round.beats.findIndex((b) => b.trickNo === ladder.trick) ?? 0));
  const [paused, setPaused] = useState(false);
  const [speed, setSpeed] = useState<Speed>(savedSpeed);
  const [seat, setSeatNow] = useState(ladder?.round.doc.seat ?? 0);
  // the last move was a jump (a trick skip or a seat change), not a
  // play: the companions keep still for it
  const [jumped, setJumped] = useState(false);
  const setSeat = (s: number) => { setJumped(true); setSeatNow(s); };
  // everyone's hand beside a smaller table, in place of one seat's view; a bots' game has no other view
  const [opened, setPanel] = useState(savedPanel);
  const panel = !!ladder || opened;
  const openPanel = (open: boolean) => { setPanel(open); savePanel(open); setKitty(null); setMenu(false); setJumped(true); };
  const [menu, setMenu] = useState(false);
  const menuAnchor = useRef<HTMLDivElement | null>(null);
  const menuBox = useRef<HTMLDivElement | null>(null);
  // the menu is drawn in the screen's pop-up layer, under ⋯ (popLayer.tsx)
  const menuLayer = usePopLayer(menuAnchor, menu);
  // a tap anywhere else closes it
  useEffect(() => {
    if (!menu) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!menuAnchor.current?.contains(t) && !menuBox.current?.contains(t)) setMenu(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [menu]);
  const [kitty, setKitty] = useState<HTMLButtonElement | null>(null);
  // the next round, read while the round-end card holds, and when it may play
  const next = useRef<Loaded | null>(null);
  const holdTimer = useRef<number | null>(null);
  const endedAt = useRef<number | null>(null);
  // the table on screen: a late answer about any other is dropped
  const table = useRef<string | null>(null);
  // what a waiting reply says now: the round in play, and the code Take a seat joins
  const [live, setLive] = useState<{ round: number | null; code: string | null; watchers?: number | undefined }>({ round: null, code: null });
  const root = useRef<HTMLDivElement>(null);
  const board = useBoard();
  const dressed = useDressed();
  const handRects = useRef<HandRects>(new Map());

  const dropNext = () => {
    next.current = null;
    if (holdTimer.current !== null) window.clearTimeout(holdTimer.current);
    holdTimer.current = null;
  };
  // the table the watch's telemetry is about: another table drawn ends that
  // table's watch and begins the next one's; the next round of the same
  // table keeps it
  const usageTable = useRef<string | null>(null);
  // This mount's reads: made as the screen mounts and dead once it unmounts
  // (React's development double mount makes two), so an answer to a dead
  // run's read is never drawn and schedules nothing.
  const run = useRef<Run | null>(null);
  /** True for an answer to a read of a dead run: it is not shown, and that
   *  run's session leaves again, since the server may have counted the
   *  watcher as it answered, after the first leave arrived. */
  const late = (r: Run, res: WatchFetch) => {
    if (!r.dead) return false;
    if (res.ok && !res.doc.rerun) leaveWatch(r.session);
    return true;
  };
  const show = (l: Loaded, why: WatchBy = "ended") => {
    dropNext();
    if (usageTable.current !== null && usageTable.current !== l.doc.table) {
      if (why === "next") setPaused(false);
      watchUsage.left(why);
      watchUsage.begin("next");
    }
    usageTable.current = l.doc.table;
    watchUsage.shown(l.doc.rerun ? "replay" : "live");
    table.current = l.doc.table;
    setLoaded(l);
    setLive({ round: l.doc.live_round, code: l.doc.code, watchers: l.doc.watchers });
    setAt(0);
    setSeat(l.doc.seat ?? 0);
    setKitty(null);
    endedAt.current = null;
  };
  // One watch read at a time (`Run`): every read may move where the server
  // counts this watcher, so the table drawn is the one the last read settled on.
  const send = (r: Run, read: (session: number) => Promise<WatchFetch>): Promise<WatchFetch> => {
    r.busy = true;
    return read(r.session).finally(() => {
      r.busy = false;
      const go = r.waiting;
      r.waiting = null;
      if (go && !r.dead) go();
    });
  };
  /** The live run, when a follow may be sent now: nothing on its way, no
   *  pick under way. */
  const idleRun = (): Run | null => {
    const r = run.current;
    return r && !r.dead && !r.busy && !r.picking ? r : null;
  };
  // the table drawn, followed at once: after a pick that drew no other
  // table, this read (numbered after the pick's) counts the watcher there again
  const reassert = () => {
    const doc = loadedRef.current?.doc;
    const r = idleRun();
    if (!doc || !r || doc.rerun || table.current !== doc.table) return;
    void send(r, (e) => followWatch(doc.table, next.current?.doc.round ?? doc.round ?? 0, e)).then((res) => {
      if (late(r, res)) return;
      if (res.ok && res.doc.waiting && table.current === doc.table) {
        setLive({ round: res.doc.live_round, code: res.doc.code, watchers: res.doc.watchers });
      }
    });
  };
  // a table to watch: the first, or another by Next table (`why` "next") or
  // in place of one that is gone. "Nobody is playing" is said only when the
  // server says so (its 404); a read that fails or brings a round that cannot
  // be drawn is tried once more, a second such read closes the watch with a
  // toast, and one while a table is on screen keeps that table. A Next asked
  // while a pick is under way waits for it: the pick's table is drawn, and
  // then one more pick goes on from there.
  const pick = (skip: string | null, why: "next" | "gone" | null = null) => {
    const r = run.current;
    if (!r || r.dead) return;
    if (r.picking) {
      if (why === "next") r.more = true;
      return;
    }
    r.picking = true;
    // a round buffered behind the card is dropped only when another table
    // is shown (`show`); the same table brought back keeps it and its hold
    const settle = (drew: string | null) => {
      r.picking = false;
      const again = r.more;
      r.more = false;
      if (drew !== null && again) pick(drew, "next");
      else if (drew === null) reassert();
    };
    const read = (again: boolean) => {
      const go = () => void send(r, (e) => fetchWatch(mode, skip, e)).then((res) => {
        if (late(r, res)) return;
        const l = res.ok ? load(res.doc) : null;
        const failed = res.ok ? l === null : res.reason !== "none";
        if (failed && !again) {
          r.retry = window.setTimeout(() => { r.retry = null; if (!r.dead) read(true); }, RETRY_MS);
          return;
        }
        if (l && why === "next" && l.doc.table === skip && table.current === skip) {
          // Next found no other table: the one on screen, still followed,
          // stays as it is, its round, seat and any round buffered behind it
          settle(null);
        } else if (l) {
          setNone(false);
          show(l, why ?? "next");
          settle(l.doc.rerun ? null : l.doc.table);
        } else if (loadedRef.current) {
          // the table on screen stays, and is counted there again
          settle(null);
        } else if (failed) {
          r.picking = false;
          showToast(t("watch.failed"));
          watch.close("error");
        } else {
          r.picking = false;
          setNone(true);
        }
      });
      if (r.busy) r.waiting = go;
      else go();
    };
    read(false);
  };
  // A run per mount: its session, its one read at a time, its pick. Leaving
  // (any way out unmounts this screen) or the page going away tells the
  // server the session left; a page shown again from the back-forward cache
  // watches on as a new session.
  useEffect(() => {
    if (ladder) return;
    const r: Run = { dead: false, session: nextWatchSession(), busy: false, picking: false,
                     waiting: null, more: false, retry: null };
    run.current = r;
    const hide = () => leaveWatch(r.session);
    const back = (e: PageTransitionEvent) => { if (e.persisted) r.session = nextWatchSession(); };
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", back);
    pick(null);
    return () => {
      r.dead = true;
      r.waiting = null;
      if (r.retry !== null) window.clearTimeout(r.retry);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", back);
      leaveWatch(r.session);
      dropNext();
    };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const beats = loaded?.beats ?? [];
  const beat = beats[Math.min(at, Math.max(0, beats.length - 1))];
  const atEnd = beat?.kind === "end";
  // the round end closed from its backdrop: the transport is reachable again,
  // and the card comes back whenever playback reaches the end once more
  const [endClosed, setEndClosed] = useState(false);
  useEffect(() => { if (!atEnd) setEndClosed(false); }, [atEnd]);

  const pace = panel ? ALL_HANDS : undefined;
  // the steady rhythm; nothing advances past the finished round's end
  useEffect(() => {
    if (!loaded || !beat || paused || atEnd) return;
    const timer = window.setTimeout(() => { setJumped(false); setAt((i) => Math.min(i + 1, beats.length - 1)); },
                                    beatMs(beat, loaded.replay.frames[beat.frame], speed, pace));
    return () => window.clearTimeout(timer);
  }, [loaded, beat, paused, atEnd, speed, beats.length, pace]);

  // While a live table's round plays back, the same read every FOLLOW_MS in
  // the foreground keeps this watcher counted at the table (the server's
  // lease is 90 s; a round plays back for longer). A finished round it
  // brings waits in `next` for the end; a hidden page reads nothing.
  useEffect(() => {
    if (!loaded || atEnd || loaded.doc.rerun) return;
    const { doc } = loaded;
    let on = true;
    const poll = window.setInterval(() => {
      const r = idleRun();
      if (document.visibilityState === "hidden" || table.current !== doc.table || !r) return;
      void send(r, (e) => followWatch(doc.table, next.current?.doc.round ?? doc.round ?? 0, e)).then((res) => {
        if (late(r, res)) return;
        if (!on || table.current !== doc.table || !res.ok) return;
        if (res.doc.waiting) {
          setLive({ round: res.doc.live_round, code: res.doc.code, watchers: res.doc.watchers });
        } else if (!next.current) {
          const l = load(res.doc);
          if (l && l.doc.table === doc.table && l.doc.round !== doc.round) next.current = l;
        }
      });
    }, FOLLOW_MS);
    return () => { on = false; window.clearInterval(poll); };
  }, [loaded, atEnd]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Caught up: one timer asks about the round in play every FOLLOW_MS until
  // it finishes; that round then plays once the card has held CARD_HOLD_MS.
  // Stepping back from the end keeps a round already read, and reaching the
  // end again holds the card afresh and then plays it.
  useEffect(() => {
    if (!loaded || !atEnd) return;
    if (endedAt.current === null) endedAt.current = Date.now();
    const { doc } = loaded;
    let on = true;
    const hold = (go: () => void) => {
      const wait = CARD_HOLD_MS - (Date.now() - (endedAt.current ?? 0));
      if (holdTimer.current !== null) window.clearTimeout(holdTimer.current);
      holdTimer.current = window.setTimeout(() => {
        holdTimer.current = null;
        if (on) go();
      }, Math.max(0, wait));
    };
    const play = (l: Loaded) => {
      next.current = l;
      hold(() => {
        if (next.current === l && table.current === doc.table) show(l);
      });
    };
    const ask = () => {
      const r = idleRun();
      if (next.current || table.current !== doc.table || !r) return;
      void send(r, (e) => doc.rerun ? fetchWatch(mode, null, e) : followWatch(doc.table, doc.round ?? 0, e)).then((res) => {
        if (late(r, res)) return;
        if (!on || table.current !== doc.table) return;
        if (res.ok && res.doc.waiting) {
          setLive({ round: res.doc.live_round, code: res.doc.code, watchers: res.doc.watchers });
        } else if (res.ok) {
          const l = load(res.doc);
          if (l && (l.doc.table !== doc.table || l.doc.round !== doc.round)) play(l);
        } else if (res.reason === "none" && !doc.rerun) {
          // the table is gone: nothing more is asked of it or offered at it,
          // whether or not another table is found in its place
          table.current = null;
          setLive({ round: null, code: null });
          pick(doc.table, "gone");
        }
      });
    };
    let poll: number | undefined;
    if (ladder) {
      if (!loaded.doc.last) hold(ladder.advance);
    } else {
      if (next.current) play(next.current);
      else ask();
      poll = window.setInterval(ask, FOLLOW_MS);
    }
    return () => {
      on = false;
      window.clearInterval(poll);
      if (holdTimer.current !== null) window.clearTimeout(holdTimer.current);
      holdTimer.current = null;
      endedAt.current = null;
    };
  }, [loaded, atEnd]);  // eslint-disable-line react-hooks/exhaustive-deps

  useTurn(root, seat);

  const leave = ladder?.leave ?? (() => watch.close());
  // Escape leaves, unless it is closing something drawn over the table
  // first: the menu, the kitty peek or the round end card (each closes itself)
  const cardShown = atEnd && !!loaded && !!loaded.replay.frames[beat.frame].result && !endClosed;
  useEffect(() => { if (cardShown) setKitty(null); }, [cardShown]);
  useEffect(() => {
    if (kitty || cardShown) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (menu) setMenu(false);
      else if (ladder) ladder.leave();
      else if (panel) openPanel(false);
      else watch.close("escape");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [kitty, cardShown, menu, panel, ladder]);
  if (!loaded || !beat) {
    return (
      <div className="table-screen watch-screen watch-empty">
        {none ? <p className="watch-none" role="status">{t("watch.nothing")}</p> : null}
        <button type="button" className="btn" onClick={leave}>{t("common.leave")}</button>
      </div>
    );
  }

  const { replay, doc } = loaded;
  const { setup } = replay;
  const hand = handAt(replay, beat, seat);
  const lifted = liftedIds(hand, beat, seat);
  const state = watchState(loaded, beat, seat, hand);
  const frame = replay.frames[beat.frame];
  const order = tabOrder(doc.seat ?? 0);
  const opponents = state.players.filter((p) => p.seat !== seat);
  const buried = loaded.buried ?? setup.kitty ?? [];
  const kittyShown = beat.kind !== "bury" && beat.kind !== "buryLift" && buried.length > 0;
  const end = frame.result;
  // a phone's strip ends short of the top seat's name, so watch.css leaves the round's number off there
  const roundLabel = doc.rerun ? t("watch.replay")
    : <span><span className="watch-round-n">{t("me.games.round", { n: doc.round ?? 0 })} · </span><span className="watch-round-was">{t("watch.previousRound")}</span></span>;
  const caughtUp = live.round !== null && doc.round !== undefined && live.round > doc.round
    ? t("watch.inPlay", { n: live.round }) : null;
  const goTo = (i: number) => { setKitty(null); setJumped(true); setAt(i); };
  const transport = {
    atStart: at === 0, atEnd, paused, speed, toggle: () => setPaused((p) => !p),
    faster: () => { const s = nextSpeed(speed); setSpeed(s); saveSpeed(s); },
  };
  // a trick worth 10 or more, as it is won: the watcher's own companion cheers it
  const big = frame.winner !== null && (frame.trickPoints ?? 0) >= CHEER_POINTS && beat.kind === "play" ? beat.frame : null;
  const takeSeat = () => {
    watch.close("seat");
    if (doc.mode === "ranked" || !live.code) {
      queue.setPlayMode(doc.mode);
      rounds.noteEntry("queue");
      queue.join();
    } else {
      codes.open(live.code);
    }
  };
  const kittyButton = kittyShown ? (
    <button type="button" className="watch-kitty" aria-label={t("watch.kitty")}
            aria-haspopup="dialog" {...tapHandlers<HTMLButtonElement>((e) => setKitty(e.currentTarget))}>
      <Card className="stacked" /><Card className="stacked" /><Card className="stacked" />
    </button>
  ) : null;
  const seatLabel = doc.mode === "ranked" || !live.code ? t("home.play") : t("watch.takeSeat");

  return (
    <div ref={root} className="table-screen watch-screen phase-play" {...boardProps(board)}>
      <div className="hud watch-hud">
        <div className="hud-bar">
          <div className="hud-group" />
          <div className="hud-group">
            {/* a live table: how many watch it, and that this is the round before the one in play */}
            <span className="chip watch-round"><Icon d={ICON.eye} />
              {!doc.rerun && live.watchers ? <span className="watch-count" aria-label={t("watch.watching", { n: live.watchers })}>{live.watchers}</span> : null}
              {ladder ? <><span className="ladder-beta">{t("watch.beta")}</span> {t("me.games.round", { n: doc.round ?? 0 })}</> : roundLabel}</span>
            <Levels state={state} />
            <TrumpChip state={state} />
            <span className="chip points-chip">
              <span className="points-big">{frame.attackerPoints}</span>
              <span className="points-target">/80</span>
            </span>
          </div>
          <div className="hud-group">
            {/* the table changes under these on every play, and iOS WebKit
                holds a tap's click back until it settles: they answer the
                touch itself (tap.ts) */}
            {ladder ? null : <div className="hud-more watch-hands-btn">
              <button type="button" className="hud-more-btn watch-close" aria-label={t(panel ? "watch.closeHands" : "watch.allHands")}
                      aria-expanded={panel} {...tapHandlers(() => openPanel(!panel))}><Icon d={panel ? ICON.close : ICON.hands} /></button>
            </div>}
            {panel && !ladder ? null : doc.rerun ? (
              // a replay has nothing but Leave there: one tap, no menu
              <div className="hud-more">
                <button type="button" className="hud-more-btn watch-close" aria-label={t("common.leave")}
                        {...tapHandlers(leave)}><Icon d={ICON.close} /></button>
              </div>
            ) : (
              <div className="hud-more" ref={menuAnchor}>
                <button type="button" className="hud-more-btn" aria-label={t("watch.menu")} aria-haspopup="menu"
                        aria-expanded={menu} {...tapHandlers(() => setMenu((m) => !m))}>⋯</button>
                {menu ? menuLayer.portal(
                  <div className="hud-menu" role="menu" ref={menuBox} style={menuLayer.style}>
                    <button className="hud-menu-row" role="menuitem"
                            {...tapHandlers(() => { setMenu(false); pick(doc.table, "next"); })}>{t("watch.next")}</button>
                    <div className="hud-menu-sep" role="separator" />
                    <button className="hud-menu-row leave" role="menuitem" {...tapHandlers(leave)}>{t("common.leave")}</button>
                  </div>,
                ) : null}
              </div>
            )}
          </div>
        </div>
      </div>
      <PopLayer />
      {panel ? <WatchPanel loaded={loaded} at={at} seat={seat} go={goTo} transport={transport} kitty={atEnd ? null : kittyButton}
                           href={ladder ? `/ladder/games/${doc.table}/${doc.round}` : null} /> : <div className="felt">
        {dressed ? <Suspense fallback={null}><TableBoard board={dressed} state={state} watching /></Suspense> : null}
        <TableCompanions key={doc.table} state={state} watch={{ quiet: jumped, fast: speed === 2, cardShown, cheer: big }} />
        {opponents.map((p) => (
          <div key={p.seat} className="watch-seat" onClick={() => setSeat(p.seat)}>
            <OpponentPanel player={p} state={state} readOnly />
          </div>
        ))}
        <TrickArea state={state} trick={state.trick}
                   winner={beat.kind === "play" || beat.kind === "end" ? frame.winner : null}
                   declaration={null} handRects={handRects} mark={!dressed} />
        <div className="you-area">
          <div className="watch-tabs-row">
            <div className="watch-controls">
              <Transport {...transport} back={() => goTo(backTrick(beats, at))} forward={() => goTo(forwardTrick(beats, at))} />
            </div>
            <div className="watch-tabs" role="tablist" aria-label={t("watch.players")}>
              {order.map((s) => {
                const p = setup.players[s];
                const name = displayName(p.name, p.is_bot);
                return (
                  <button key={s} type="button" role="tab" aria-selected={s === seat}
                          className={`watch-tab${s === seat ? " on" : ""}`} {...tapHandlers(() => setSeat(s))}>
                    <span className={`seat-dot t${s % 2}`} aria-hidden="true" />
                    {setup.banker === s ? <span className="banker-crown" aria-hidden="true">👑</span> : null}
                    <span className="watch-tab-name">{name}</span>
                    <span className="watch-tab-n">{handAt(replay, beat, s).length}</span>
                  </button>
                );
              })}
            </div>
            <div className="watch-kitty-slot">{kittyButton}</div>
          </div>
          <div className="watch-hand" key={seat}>
            <Hand hand={hand} selected={lifted} selectable={false} onToggle={noToggle} rects={handRects} />
          </div>
        </div>
      </div>}
      {kitty && kittyShown && !cardShown ? (
        <KittyPeek cards={buried} onClose={() => {
          setKitty(null);
          kitty.focus({ preventScroll: true });
        }} />
      ) : null}
      {atEnd && end && !endClosed ? (
        <RoundEndModal state={{ ...state, you: 4 + (seat % 2) }} result={asResult(end, loaded.buried)}
                       watch={{
                         note: caughtUp,
                         onDismiss: () => setEndClosed(true),
                         primary: ladder ? (!doc.last && <button type="button" className="btn primary big gold"
                           onClick={ladder.advance}>{t("roundend.nextRound")}</button>) :
                           <button type="button" className="btn primary big gold" onClick={takeSeat}>{seatLabel}</button>,
                         leave: <button type="button" className="btn danger big dialog-leave-btn" onClick={leave}>{t("common.leave")}</button>,
                       }} />
      ) : null}
    </div>
  );
}

