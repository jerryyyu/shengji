// The board on a live table: under the cards, hearing taps on bare felt that
// land on a widget and the moments of the game each widget answers. Loaded
// only when the board in use has art. Nothing here is sent anywhere.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { NOT_FELT, PANELS, framed, framedPoint } from "../companion/feltTap";
import type { GameState } from "../protocol";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { cueOf, widgetsOn } from "./moments";
import type { TableBoard as Board } from "./registry";
import { boardScale, hitArea, isPhoneFelt, meets, spotOf } from "./slots";
import type { BoardArt as Art, Box, SlotId } from "./types";
import { useArt } from "./useArt";
import { boardUsage } from "./usage";

/** What a widget gives way to: it is not drawn where its touch area would meet one. */
const CONTROLS = ".opponent, .hud-group, .hud-more, .chat-launch, .watchers-chip, .last-trick-btn, .watch-controls, .watch-tabs";

/** An element's box in `felt`'s own px: a portrait phone draws the table turned a quarter turn. */
function boxIn(felt: Element, el: Element): Box {
  const f = framed(felt, felt.getBoundingClientRect());
  const b = framed(el, el.getBoundingClientRect());
  return [b.x - f.x, b.y - f.y, b.w, b.h];
}

/** Each of `art`'s widgets drawn on `felt` and where a tap on it may land. */
const areasIn = (felt: Element, art: Art, u: number): { slot: SlotId; area: Box }[] =>
  art.widgets.flatMap((w) => {
    const el = felt.querySelector(`.board-slot[data-slot="${w.slot}"]`);
    return el ? [{ slot: w.slot, area: hitArea(spotOf(w), boxIn(felt, el), u) }] : [];
  });

/** The slots with no room here: another control stands where the widget's tap would land. */
function crowded(felt: Element, art: Art, u: number): string {
  const controls = [...(felt.closest(".table-screen") ?? felt).querySelectorAll(CONTROLS)]
    .map((c) => boxIn(felt, c)).filter((b) => b[2] > 0 && b[3] > 0);
  return areasIn(felt, art, u).filter(({ area }) => controls.some((c) => meets(area, c))).map((s) => s.slot).join("");
}

/** On a phone the left wall is behind the left seat's companion, and the
 *  floor is where the right seat's stands when a person holds it: no taps there. */
function blockedOn(state: GameState, height: number): string {
  if (!isPhoneFelt(height)) return "";
  const right = state.players.find((p) => p.seat === (state.you + 3) % 4);
  return right && !right.is_bot && !right.left ? "FL" : "L";
}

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

/** Hears taps on bare felt; `on` answers one at a point with whether a
 *  widget took it. It runs before the companions' own listener on the felt,
 *  which leaves a tap already taken alone. */
function useFeltTap(felt: Element | null, on: (at: Box) => boolean): void {
  const answer = useRef(on);
  answer.current = on;
  useEffect(() => {
    if (!felt) return;
    let panelAtDown = false;
    const down = () => { panelAtDown = document.querySelector(PANELS) !== null; };
    const tap = (e: Event) => {
      const { target } = e;
      if (!(e instanceof MouseEvent) || !(target instanceof Element) || target.closest(NOT_FELT)) return;
      if (panelAtDown || document.querySelector(PANELS)) return;
      const f = framed(felt, felt.getBoundingClientRect());
      const p = framedPoint(felt, e.clientX, e.clientY);
      if (answer.current([p.x - f.x, p.y - f.y, 0, 0])) e.preventDefault();
    };
    document.addEventListener("pointerdown", down, true);
    felt.addEventListener("click", tap, true);
    return () => {
      document.removeEventListener("pointerdown", down, true);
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
  const [hidden, setHidden] = useState("");
  const size = useSize(felt);
  const u = boardScale(size.h);

  // the seats and the header settle with the phase, the players and who watches
  const around = JSON.stringify([state.phase, state.watchers, state.players.map((p) => [p.name, p.is_bot, p.left])]);
  useLayoutEffect(() => {
    if (felt) setHidden(crowded(felt, art, u));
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

  const off = hidden + blockedOn(state, size.h);
  useFeltTap(felt, (at) => {
    if (!felt || !widgetsOn(state, watching)) return false;
    const hit = areasIn(felt, art, u).find(({ slot, area }) => !off.includes(slot) && meets(at, area));
    if (hit && widgets.current?.tap(hit.slot)) boardUsage.count(hit.slot);
    return hit !== undefined;
  });
  const boxOf = useCallback((el: Element | null): Box => (felt && el ? boxIn(felt, el) : [0, 0, 0, 0]), [felt]);

  return (
    <div className="board-host" ref={(el) => setFelt(el?.parentElement ?? null)}>
      {size.h > 0 ? <BoardArt art={art} u={u} hidden={hidden} handle={widgets} boxOf={boxOf} /> : null}
    </div>
  );
}
