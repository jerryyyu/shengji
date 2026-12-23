// A board as the Collection shows it: the phone table's own frame, drawn
// small, with nobody at it. The stage shows the whole table or its upper
// right corner. In both, on any board, a tap on a widget, on the centre art or
// on a prop plays what it plays at the table, by the table's own runner.
import { useLayoutEffect, useRef, useState } from "react";
import type { MouseEvent, ReactNode, Ref } from "react";
import { haptic } from "../native";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { nameOf } from "./names";
import type { TableBoard } from "./registry";
import { FRAME, WINDOW_BOX, ZONE, edgeOf, spotOf } from "./slots";
import { boardProps } from "./tokens";
import type { VarStyle } from "./tokens";
import type { BoardArt as Art, Box, SlotId, Widget } from "./types";
import { useArt } from "./useArt";

/** The frame's safe areas, a phone's held sideways. */
const SAFE = 47;
/** The smallest a widget's button is on screen, in px. */
const TOUCH = 44;
export type BoardView = "table" | "closeUp";
/** What of the frame each view shows: its left edge, top, width and height. */
const WINDOW: Record<BoardView, readonly [number, number, number, number]> = {
  table: [0, 0, FRAME.w, FRAME.h], closeUp: [441, 0, 403, 269],
};

/** The whole frame at `k` px to its own, its point (x, y) at the box's top left. */
function Frame({ board, k, x = 0, y = 0, sparks = "", handle, children }: {
  board: TableBoard; k: number; x?: number; y?: number; sparks?: string; handle?: Ref<BoardHandle>; children?: ReactNode;
}) {
  const art = useArt(board);
  const felt = useRef<HTMLDivElement>(null);
  const { style, ...props } = boardProps(board);
  const framed: VarStyle = { ...style, "--safe-l": `${SAFE}px`, "--safe-r": `${SAFE}px`, transform: `scale(${k}) translate(${-x}px, ${-y}px)` };
  const boxOf = (el: Element | null): Box => {
    const f = felt.current?.getBoundingClientRect();
    const b = el?.getBoundingClientRect();
    return f && b ? [(b.left - f.left) / k, (b.top - f.top) / k, b.width / k, b.height / k] : [0, 0, 0, 0];
  };
  return (
    <div className="board-frame" {...props} style={framed}>
      <div className="felt" ref={felt}>
        {board.drawn.kind === "undrawn" ? null : <div className="table-emblem" aria-hidden="true">升级</div>}
        {art ? <BoardArt art={art} u={1} sparks={sparks} handle={handle ?? null} boxOf={boxOf} /> : null}
        {children}
      </div>
    </div>
  );
}

/** A tile's strip of `board`: the middle of the table, still. */
export function BoardStrip({ board }: { board: TableBoard }) {
  return <span className="board-strip"><Frame board={board} k={0.42} x={FRAME.w / 2} y={150} /></span>;
}

/** A widget's button on the stage, `k` px to a unit: its name and its focus.
 *  A pointer's tap is the stage's to place (`slotUnder`), so where two reach
 *  over each other on a small stage the nearer one is played. */
function WidgetTap({ widget, k }: { widget: Widget; k: number }) {
  const spot = spotOf(widget);
  const [hw, hh] = spot.hit;
  const width = Math.max(hw, TOUCH / k);
  const height = Math.max(hh, TOUCH / k);
  const { edge, at } = edgeOf(spot, width, 1);
  return (
    <button type="button" className="board-tap" data-taps={widget.slot} aria-label={nameOf(widget.names)}
            style={{ [edge]: at, top: Math.max(0, spot.y - height / 2), width, height }} />
  );
}

/** How far, as a share of what it may land in, a point is from the middle of `el`; over 1, outside.
 *  The area is `hw` by `hh` units at `k` px each, and never smaller than a finger. */
function reach(el: Element, [px, py]: readonly [number, number], [hw, hh]: readonly [number, number], k: number): number {
  const b = el.getBoundingClientRect();
  return Math.max(Math.abs(px - b.left - b.width / 2) / (Math.max(hw * k, TOUCH) / 2), Math.abs(py - b.top - b.height / 2) / (Math.max(hh * k, TOUCH) / 2));
}
/** The widget a tap at `point` on `stage` plays: its own, or the one that plays the prop or the centre art under it.
 *  Of what a finger covers on a small stage, the nearest. */
function slotUnder(stage: Element, art: Art, point: readonly [number, number], k: number): SlotId | null {
  const playing = (what: "centre" | "props") => art.widgets.find((w) => w.plays?.includes(what))?.slot ?? null;
  const near = [
    ...art.widgets.map((w) => ({ slot: w.slot, el: stage.querySelector(`.board-slot[data-slot="${w.slot}"]`), hit: spotOf(w).hit })),
    ...[...stage.querySelectorAll(".board-prop")].map((el) => ({ slot: playing("props"), el, hit: [WINDOW_BOX, WINDOW_BOX] as const })),
  ].map(({ slot, el, hit }) => ({ slot, far: el ? reach(el, point, hit, k) : Infinity })).sort((a, b) => a.far - b.far)[0];
  if (near && near.far <= 1) return near.slot;
  const middle = stage.querySelector(".board-centre")?.getBoundingClientRect();
  return middle && Math.hypot(point[0] - middle.left, point[1] - middle.top) <= ZONE.up * k ? playing("centre") : null;
}

/** The selected board in the Collection's stage. */
export function BoardStage({ board, view }: { board: TableBoard; view: BoardView }) {
  const box = useRef<HTMLDivElement>(null);
  const widgets = useRef<BoardHandle>(null);
  const [width, setWidth] = useState(0);
  const art = useArt(board);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const read = () => setWidth(el.clientWidth);
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const [x, y, w, h] = WINDOW[view];
  const k = (width || w) / w;
  // the tap marks keep a size that can be seen however small the table is drawn
  const shape: VarStyle = { "--board-window": `${w} / ${h}`, "--board-mark": Math.max(1, Math.min(2, 0.9 / k)) };
  const taps = art?.widgets ?? [];
  const under = (e: MouseEvent<HTMLElement>): SlotId | null => {
    // a key presses the button it is on, from no place on the stage
    const key = e.type === "click" && e.detail === 0 && e.target instanceof Element ? e.target.closest<HTMLElement>("[data-taps]") : null;
    if (key) return taps.find((w) => w.slot === key.dataset["taps"])?.slot ?? null;
    return art ? slotUnder(e.currentTarget, art, [e.clientX, e.clientY], k) : null;
  };
  const tap = (e: MouseEvent<HTMLElement>) => {
    const slot = under(e);
    if (slot && widgets.current?.tap(slot)) haptic("board");
  };
  const lift = () => { widgets.current?.press(null); };
  return (
    <div ref={box} className="coll-felt board-stage" style={shape} onClick={tap}
         onPointerDown={(e) => { widgets.current?.press(under(e)); }} onPointerUp={lift} onPointerLeave={lift} onPointerCancel={lift}>
      <Frame board={board} k={k} x={x} y={y} sparks={taps.map((w) => w.slot).join("")} handle={widgets}>
        {taps.map((widget) => <WidgetTap key={widget.slot} widget={widget} k={k} />)}
      </Frame>
    </div>
  );
}
