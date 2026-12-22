// A board as the Collection shows it: the phone table's own frame, drawn
// small, with nobody at it. The stage shows the whole table or its upper
// right corner, where every widget answers a tap, on any board shown.
import { useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, ReactNode, Ref } from "react";
import { locale } from "../i18n";
import { BoardArt, useArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import type { TableBoard } from "./registry";
import { FRAME, SLOTS } from "./slots";
import { boardProps } from "./tokens";
import type { Names } from "./types";

export const nameOf = (n: Names): string => ({ en: n.en, "zh-Hans": n.zh, "zh-Hant": n.hant })[locale()];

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
function Frame({ board, k, x = 0, y = 0, handle, children }: {
  board: TableBoard; k: number; x?: number; y?: number; handle?: Ref<BoardHandle>; children?: ReactNode;
}) {
  const art = useArt(board);
  const felt = useRef<HTMLDivElement>(null);
  const { style, ...props } = boardProps(board);
  return (
    <div className="board-frame" {...props}
         style={{ ...style, "--safe-l": `${SAFE}px`, "--safe-r": `${SAFE}px`, transform: `scale(${k}) translate(${-x}px, ${-y}px)` } as CSSProperties}>
      <div className="felt" ref={felt}>
        {board.drawn.kind === "undrawn" ? null : <div className="table-emblem" aria-hidden="true">升级</div>}
        {art ? (
          <BoardArt art={art} u={1} handle={handle ?? null} boxOf={(el) => {
            const f = felt.current!.getBoundingClientRect();
            const b = el.getBoundingClientRect();
            return [(b.left - f.left) / k, (b.top - f.top) / k, b.width / k, b.height / k];
          }} />
        ) : null}
        {children}
      </div>
    </div>
  );
}

/** A tile's strip of `board`: the middle of the table, still. */
export function BoardStrip({ board }: { board: TableBoard }) {
  return <span className="board-strip"><Frame board={board} k={0.42} x={FRAME.w / 2} y={150} /></span>;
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
  return (
    <div ref={box} className="coll-felt board-stage" style={{ "--board-window": `${w} / ${h}` } as CSSProperties}>
      <Frame board={board} k={k} x={x} y={y} handle={widgets}>
        {view === "closeUp" ? art?.widgets.map(({ slot, names }) => {
          const { side, x: from, y: mid, hit } = SLOTS[slot];
          const [bw, bh] = [Math.max(hit[0], TOUCH / k), Math.max(hit[1], TOUCH / k)];
          return (
            <button key={slot} type="button" className="board-tap" aria-label={nameOf(names)}
                    style={{ [side]: SAFE + from - bw / 2, top: Math.max(0, mid - bh / 2), width: bw, height: bh }}
                    onClick={() => widgets.current?.tap(slot)} />
          );
        }) : null}
      </Frame>
    </div>
  );
}
