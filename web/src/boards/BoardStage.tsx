// A board as the Collection shows it: the phone table's own frame, drawn
// small, with nobody at it. The stage shows the whole table or its upper
// right corner, where every widget answers a tap, on any board shown.
import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode, Ref } from "react";
import { haptic } from "../native";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { nameOf } from "./names";
import type { TableBoard } from "./registry";
import { FRAME, edgeOf, spotOf } from "./slots";
import { boardProps } from "./tokens";
import type { VarStyle } from "./tokens";
import type { Box, Widget } from "./types";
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

/** A widget's button on the stage, `k` px to a unit: its touch area, and never under a finger's. */
function WidgetTap({ widget, k, onTap, onPress }: { widget: Widget; k: number; onTap: () => void; onPress: (down: boolean) => void }) {
  const spot = spotOf(widget);
  const [hw, hh] = spot.hit;
  const width = Math.max(hw, TOUCH / k);
  const height = Math.max(hh, TOUCH / k);
  const { edge, at } = edgeOf(spot, width, 1);
  return (
    <button type="button" className="board-tap" aria-label={nameOf(widget.names)} onClick={onTap}
            onPointerDown={() => onPress(true)} onPointerUp={() => onPress(false)} onPointerLeave={() => onPress(false)} onPointerCancel={() => onPress(false)}
            style={{ [edge]: at, top: Math.max(0, spot.y - height / 2), width, height }} />
  );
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
  const shape: VarStyle = { "--board-window": `${w} / ${h}` };
  const taps = view === "closeUp" ? art?.widgets ?? [] : [];
  return (
    <div ref={box} className="coll-felt board-stage" style={shape}>
      <Frame board={board} k={k} x={x} y={y} sparks={taps.map((w) => w.slot).join("")} handle={widgets}>
        {taps.map((widget) => <WidgetTap key={widget.slot} widget={widget} k={k} onTap={() => { if (widgets.current?.tap(widget.slot)) haptic("board"); }}
                                        onPress={(down) => widgets.current?.press(down ? widget.slot : null)} />)}
      </Frame>
    </div>
  );
}
