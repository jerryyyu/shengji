// The board on a live table: under the cards, hearing taps on bare felt that
// land on a widget and the moments of the game each widget answers. Loaded
// only when the board in use has art. Nothing here is sent anywhere.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { trickTaken } from "../companion/beats";
import { NOT_FELT, PANELS, framed, framedPoint } from "../companion/TableCompanions";
import type { GameState } from "../protocol";
import { BoardArt, useArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import type { TableBoard as Board } from "./registry";
import { SLOTS, boardScale, isPhoneFelt } from "./slots";
import type { BoardArt as Art, Box, Cue, SlotId } from "./types";
import { boardUsage } from "./usage";

/** A trick worth this many points is a `trick20`. */
const BIG_TRICK = 20;
/** What a widget gives way to: it is not drawn where its touch area would meet one. */
const CONTROLS = ".opponent, .hud-group, .hud-more, .chat-launch, .watchers-chip, .last-trick-btn, .watch-controls, .watch-tabs";

/** Whether the table leaves you free to play with it: nothing is being
 *  dealt, no play, declaration or bury waits on you, and the round's result
 *  is not up. A watcher has no turn. */
export function widgetsOn(state: GameState, watching: boolean): boolean {
  if (state.phase === "round_end" || state.phase === "deal") return false;
  if (watching || state.joining_you === true) return true;
  if (state.phase === "declare") return state.passed.includes(state.you);
  return state.turn !== state.you && !(state.phase === "bury" && state.banker === state.you);
}

/** What the game did on this frame that a widget may answer. A round won
 *  shows once its result has closed, in place of the new deal that closes it. */
export function cueOf(state: GameState, prev: GameState | null): Cue | null {
  if (!prev || prev.room !== state.room) return null;
  const ours = state.players.find((p) => p.seat === state.you)?.team;
  if (prev.phase === "round_end" && state.phase !== "round_end") return prev.round_result?.winner_team === ours ? "won" : "deal";
  if (state.phase === "deal" && prev.phase !== "deal") return "deal";
  const last = state.last_trick;
  if (last && last.points >= BIG_TRICK && trickTaken(state, prev)
    && state.players.find((p) => p.seat === last.winner)?.team === ours) return "trick20";
  return null;
}

const meets = (a: Box, b: Box) => a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];

/** An element's box in `felt`'s own px: a portrait phone draws the table turned a quarter turn. */
function boxIn(felt: Element, el: Element): Box {
  const f = framed(felt, felt.getBoundingClientRect());
  const b = framed(el, el.getBoundingClientRect());
  return [b.x - f.x, b.y - f.y, b.w, b.h];
}

/** The area of the felt a tap on the widget drawn in `el` may land in. */
function hitBox(felt: Element, el: Element, slot: SlotId, u: number): Box {
  const [x, y, w, h] = boxIn(felt, el);
  const [hw, hh] = SLOTS[slot].hit;
  return [x + w / 2 - (hw * u) / 2, y + h / 2 - (hh * u) / 2, hw * u, hh * u];
}

const slotsIn = (felt: Element) => [...felt.querySelectorAll<HTMLElement>(".board-slot")]
  .map((el) => ({ el, slot: el.dataset.slot as SlotId }));

/** The slots with no room here: another control stands where the widget's tap would land. */
function crowded(felt: HTMLElement, u: number): string {
  const controls = [...(felt.closest(".table-screen") ?? felt).querySelectorAll(CONTROLS)]
    .map((c) => boxIn(felt, c)).filter((b) => b[2] > 0 && b[3] > 0);
  return slotsIn(felt).filter(({ el, slot }) => controls.some((c) => meets(hitBox(felt, el, slot, u), c))).map((s) => s.slot).join("");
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
  const host = useRef<HTMLDivElement>(null);
  const widgets = useRef<BoardHandle>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [hidden, setHidden] = useState("");
  const u = boardScale(size.h);
  const felt = () => host.current?.parentElement ?? null;

  useLayoutEffect(() => {
    const el = felt();
    if (!el) return;
    const read = () => setSize((s) => (s.w === el.offsetWidth && s.h === el.offsetHeight ? s : { w: el.offsetWidth, h: el.offsetHeight }));
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // the seats and the header settle with the phase, the players and who watches
  const around = JSON.stringify([state.phase, state.watchers, state.players.map((p) => [p.name, p.is_bot, p.left])]);
  useLayoutEffect(() => {
    const el = felt();
    if (el) setHidden(crowded(el, u));
  }, [around, u, size, art]);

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

  // the floor is where the right seat's companion stands on a phone, and the left wall is behind the left seat's
  const right = state.players.find((p) => p.seat === (state.you + 3) % 4);
  const blocked = isPhoneFelt(size.h) ? (right && !right.is_bot && !right.left ? "FL" : "L") : "";
  const live = useRef({ on: false, off: "", u });
  live.current = { on: widgetsOn(state, watching), off: hidden + blocked, u };
  useEffect(() => {
    const el = felt();
    if (!el) return;
    let panelAtDown = false;
    const down = () => { panelAtDown = document.querySelector(PANELS) !== null; };
    // before the companions' own listener on the felt, which leaves a tap already taken alone
    const tap = (e: MouseEvent) => {
      const target = e.target as Element | null;
      if (!live.current.on || !target || target.closest(NOT_FELT) || panelAtDown || document.querySelector(PANELS)) return;
      const f = framed(el, el.getBoundingClientRect());
      const p = framedPoint(el, e.clientX, e.clientY);
      const at: Box = [p.x - f.x, p.y - f.y, 0, 0];
      const hit = slotsIn(el).find(({ el: s, slot }) => !live.current.off.includes(slot) && meets(at, hitBox(el, s, slot, live.current.u)));
      if (!hit) return;
      e.preventDefault();
      if (widgets.current?.tap(hit.slot)) boardUsage.count(hit.slot);
    };
    document.addEventListener("pointerdown", down, true);
    el.addEventListener("click", tap, true);
    return () => {
      document.removeEventListener("pointerdown", down, true);
      el.removeEventListener("click", tap, true);
    };
  }, []);

  return (
    <div className="board-host" ref={host}>
      {size.h > 0 ? <BoardArt art={art} u={u} hidden={hidden} handle={widgets} boxOf={(el) => boxIn(felt()!, el)} /> : null}
    </div>
  );
}
