// The board on a live table: under the cards, hearing taps on bare felt that
// land on a widget and the moments of the game each widget answers. Loaded
// only when the board in use has art. Nothing here is sent anywhere.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { NOT_FELT, PANELS, framed, framedPoint } from "../companion/feltTap";
import { haptic } from "../native";
import type { GameState } from "../protocol";
import { BoardArt } from "./BoardArt";
import type { BoardHandle, Fits } from "./BoardArt";
import { satAt, sparked, tapped } from "./cues";
import { cueOf, widgetsOn } from "./moments";
import { propsOf } from "./props";
import type { TableBoard as Board } from "./registry";
import { boardScale, fitAmong, hitArea, isPhoneFelt, meets, spotOf } from "./slots";
import type { BoardArt as Art, Box, SlotId, TapId } from "./types";
import { playedAt } from "./under";
import { useArt } from "./useArt";
import { boardUsage } from "./usage";

/** What a widget gives way to: its touch area moves off one, shrinks beside it or, with no room, is not drawn. */
const CONTROLS = ".opponent, .hud-group, .hud-more, .chat-launch, .watchers-chip, .last-trick-btn, .watch-controls, .watch-tabs";

/** An element's box in `felt`'s own px: a portrait phone draws the table turned a quarter turn. */
function boxIn(felt: Element, el: Element): Box {
  const f = framed(felt, felt.getBoundingClientRect());
  const b = framed(el, el.getBoundingClientRect());
  return [b.x - f.x, b.y - f.y, b.w, b.h];
}

/** Each of `art`'s widgets drawn on `felt` and where a tap on it may land, as `fits` has it. */
const areasIn = (felt: Element, art: Art, u: number, fits: Fits): { slot: SlotId; area: Box }[] =>
  art.widgets.flatMap((w) => {
    const el = felt.querySelector(`.board-slot[data-slot="${w.slot}"]`);
    return el ? [{ slot: w.slot, area: hitArea(spotOf(w).hit, boxIn(felt, el), u * (fits[w.slot]?.k ?? 1)) }] : [];
  });

/** The prop with a move of its own that a tap at `at` pokes: none where a companion stands. */
function propAt(felt: Element, art: Art, u: number, at: Box): TapId | null {
  if ([...felt.querySelectorAll(".tc-walk")].some((c) => meets(at, boxIn(felt, c)))) return null;
  return propsOf(art).find(({ at: id, poke }) => {
    const el = felt.querySelector(`[data-window="${id}"]`);
    return el !== null && meets(at, hitArea(poke.hit, boxIn(felt, el), u));
  })?.at ?? null;
}

/** How each widget is drawn where a control stands in its own place. Its line
 *  down the felt is where it is drawn now; how far down is the spot's own, so
 *  a widget that moved aside comes back. */
function fitsIn(felt: Element, art: Art, u: number): Fits {
  const controls = [...(felt.closest(".table-screen") ?? felt).querySelectorAll(CONTROLS)]
    .map((c) => boxIn(felt, c)).filter((b) => b[2] > 0 && b[3] > 0);
  const spots = new Map(art.widgets.map((w) => [w.slot, spotOf(w)]));
  return Object.fromEntries(areasIn(felt, art, u, {}).flatMap(({ slot, area: [x, , w, h] }) => {
    const own: Box = [x, ((spots.get(slot)?.y ?? 0) * u) - h / 2, w, h];
    return controls.some((c) => meets(own, c)) ? [[slot, fitAmong(own, controls)]] : [];
  }));
}

/** On a phone the left wall is behind the left seat's companion, and the
 *  floor is where the right seat's stands when a person holds it: no taps there. */
function blockedOn(state: GameState, height: number): string {
  if (!isPhoneFelt(height)) return "";
  const right = state.players.find((p) => p.seat === (state.you + 3) % 4);
  return right && !right.is_bot && !right.left ? "FL" : "L";
}

/** The widget a tap at `at` on `felt` plays, of those not `off`. */
function slotAt(felt: Element, art: Art, { at, u, fits, off }: { at: Box; u: number; fits: Fits; off: string }): SlotId | null {
  const middle = felt.querySelector(".board-centre");
  if (!middle) return null;
  const [x, y] = boxIn(felt, middle);
  return playedAt(art, [at[0], at[1]], {
    widget: ({ slot }) => {
      const el = off.includes(slot) ? null : felt.querySelector(`.board-slot[data-slot="${slot}"]`);
      return el && { box: boxIn(felt, el), k: u * (fits[slot]?.k ?? 1) };
    },
    props: [...felt.querySelectorAll(".board-prop:not([data-window])")].map((el) => boxIn(felt, el)), middle: [x, y], u, least: 0,
  });
}

/** The slots whose spark still shows. */
const sparksOf = (board: Board, art: Art): string => art.widgets.map((w) => w.slot).filter((s) => sparked(board.id, s)).join("");

/** The felt's size, following it. */
function useSize(felt: Element | null): { w: number; h: number } {
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    if (!(felt instanceof HTMLElement)) return;
    const read = () => setSize((s) => (s.w === felt.offsetWidth && s.h === felt.offsetHeight ? s : { w: felt.offsetWidth, h: felt.offsetHeight }));
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(felt);
    return () => ro.disconnect();
  }, [felt]);
  return size;
}

/** What lies over the art and takes no tap of its own: the deck while it is
 *  dealt, and the row your controls stand in, between them. */
const OVER_ART = ".deal-deck, .you-row, .action-bar";
/** Whether `target` is something that takes its own taps, or stands for one that does. */
const takesOwn = (target: Element): boolean => {
  const other = target.closest(NOT_FELT);
  return other !== null && !other.matches(".deal-deck") && !(other === target && other.matches(OVER_ART));
};
/** The played and declared cards and their labels. The trick area lets a touch
 *  through to the felt, so one on them is told by where they are drawn. */
const PLAYED = ".trick-play .card, .trick-play .trick-tag > *";
const onPlayed = (felt: Element, { clientX: x, clientY: y }: MouseEvent): boolean => [...felt.querySelectorAll(PLAYED)].some((el) => {
  const b = el.getBoundingClientRect();
  return x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
});
/** Hears taps on bare felt; `on` answers one at a point with whether the
 *  board took it, and `press` hears where a finger is down on the felt, then
 *  null as it lifts. It runs before the companions' own listener on the felt,
 *  which leaves a tap already taken alone. */
function useFeltTap(felt: Element | null, on: (at: Box) => boolean, press: (at: Box | null) => void): void {
  const answer = useRef({ on, press });
  answer.current = { on, press };
  useEffect(() => {
    if (!felt) return;
    let panelAtDown = false;
    /** Where on bare felt a mouse or touch event is, "card" on a played one, null anywhere else or with a panel open. */
    const at = (e: Event): Box | "card" | null => {
      const { target } = e;
      if (!(e instanceof MouseEvent) || !(target instanceof Element) || !felt.contains(target) || takesOwn(target)) return null;
      if (panelAtDown || document.querySelector(PANELS)) return null;
      if (onPlayed(felt, e)) return "card";
      const f = framed(felt, felt.getBoundingClientRect());
      const p = framedPoint(felt, e.clientX, e.clientY);
      return [p.x - f.x, p.y - f.y, 0, 0];
    };
    const down = (e: Event) => {
      panelAtDown = document.querySelector(PANELS) !== null;
      const p = at(e);
      answer.current.press(p === "card" ? null : p);
    };
    const up = () => answer.current.press(null);
    const tap = (e: Event) => {
      const p = at(e);
      // a card's tap is its own: neither the board's nor a walk
      if (p === "card" || (p && answer.current.on(p))) e.preventDefault();
    };
    const ups = ["pointerup", "pointercancel"];
    document.addEventListener("pointerdown", down, true);
    for (const name of ups) document.addEventListener(name, up, true);
    felt.addEventListener("click", tap, true);
    return () => {
      document.removeEventListener("pointerdown", down, true);
      for (const name of ups) document.removeEventListener(name, up, true);
      felt.removeEventListener("click", tap, true);
    };
  }, [felt]);
}

export default function TableBoard({ board, state, watching = false }: { board: Board; state: GameState; watching?: boolean }) {
  const art = useArt(board);
  const ground = board.drawn.kind === "art" ? board.drawn.tokens.mat[2] : null;
  // the page behind the table (a phone browser's bars, a notch's sides) takes the mat's edge colour
  useLayoutEffect(() => {
    if (ground === null) return;
    const root = document.documentElement.style;
    root.setProperty("--board-ground", ground);
    return () => { root.removeProperty("--board-ground"); };
  }, [ground]);
  return art ? <Live board={board} art={art} state={state} watching={watching} /> : null;
}

function Live({ board, art, state, watching }: { board: Board; art: Art; state: GameState; watching: boolean }) {
  const widgets = useRef<BoardHandle>(null);
  const [felt, setFelt] = useState<Element | null>(null);
  const [fits, setFits] = useState<Fits>({});
  const size = useSize(felt);
  const u = boardScale(size.h);

  // the seats and the header settle with the phase, the players and who watches
  const around = JSON.stringify([state.phase, state.watchers, state.players.map((p) => [p.name, p.is_bot, p.left])]);
  useLayoutEffect(() => {
    if (!felt) return;
    const next = fitsIn(felt, art, u);
    setFits((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next));
  }, [around, u, size, art, felt]);

  const hasWidgets = art.widgets.length > 0;
  useEffect(() => {
    boardUsage.drew(hasWidgets ? board.id : null);
    return () => boardUsage.drew(null);
  }, [board.id, hasWidgets]);

  const prev = useRef<GameState | null>(null);
  useEffect(() => {
    const cue = cueOf(state, prev.current);
    prev.current = state;
    // a watcher steps back and forward through the round, so its moments are not theirs to answer
    if (cue && !watching) widgets.current?.cue(cue);
  }, [state, watching]);

  const hidden = art.widgets.map((w) => w.slot).filter((slot) => fits[slot] === null).join("");
  const off = hidden + blockedOn(state, size.h);
  const on = widgetsOn(state);
  useEffect(() => { widgets.current?.forget(); }, [state.phase]);
  const [sparks, setSparks] = useState("");
  const { room } = state;
  useEffect(() => {
    satAt(board.id, room);
    setSparks(sparksOf(board, art));
  }, [board, art, room]);
  /** What a tap at `at` plays: a widget, or a prop with a move of its own. */
  const under = (at: Box): TapId | null => (felt && on ? slotAt(felt, art, { at, u, fits, off }) ?? propAt(felt, art, u, at) : null);
  useFeltTap(felt, (at) => {
    const spot = under(at);
    if (!spot || !widgets.current?.tap(spot)) return spot !== null;
    haptic("board");
    const slot = art.widgets.find((w) => w.slot === spot)?.slot;
    if (slot) {
      boardUsage.count(slot);
      tapped(board.id, slot);
      setSparks(sparksOf(board, art));
    }
    return true;
  }, (at) => { widgets.current?.press(at && under(at)); });
  const boxOf = useCallback((el: Element | null): Box => (felt && el ? boxIn(felt, el) : [0, 0, 0, 0]), [felt]);

  return (
    <div className="board-host" ref={(el) => setFelt(el?.parentElement ?? null)}>
      {size.h > 0 ? <BoardArt art={art} u={u} fits={fits} sparks={[...sparks].filter((s) => !off.includes(s)).join("")} handle={widgets} boxOf={boxOf} /> : null}
    </div>
  );
}
