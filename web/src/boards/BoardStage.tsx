// A board as the Collection shows it: the phone table's own frame, drawn
// small. The stage shows the whole table, or its upper right corner, with a
// game on it. In both, on any board, a tap on a widget, on the centre art or
// on a prop plays what it plays at the table, by the table's own runner.
import { useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent, ReactNode, Ref } from "react";
import { haptic } from "../native";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { StageGame } from "./StageGame";
import { nameOf } from "./names";
import type { TableBoard } from "./registry";
import { FRAME, edgeOf, spotOf } from "./slots";
import { useBoardSound } from "./sounds/useBoardSound";
import type { BoardSound } from "./sounds/useBoardSound";
import { boardProps } from "./tokens";
import type { VarStyle } from "./tokens";
import type { BoardArt as Art, Box, Spot, TapId, Widget } from "./types";
import { hopsIn, playedAt } from "./under";
import { useArt } from "./useArt";
import type { StageView } from "../components/CharacterPage";

/** The frame's safe areas, a phone's held sideways. */
const SAFE = 47;
/** The smallest a widget's button is on screen, in px. */
const TOUCH = 44;
/** The right edge of what the close-up shows of the frame, and how far down it reaches. */
const CLOSE = { right: 812, down: 167 } as const;
/** What a stage `w` by `h` px shows of the frame in `view`: its px to a unit and the frame's left edge. The whole
 *  table fills the width, on felt as tall as the stage; the close-up is its upper right corner, filling the height. */
const windowOf = (view: StageView, [w, h]: readonly [number, number]): { k: number; x: number } => {
  if (view === "inGame") return { k: w / FRAME.w, x: 0 };
  const k = h / CLOSE.down;
  return { k, x: CLOSE.right - w / k };
};
/** What the page's own chips ask of the stage: a widget played as a tap on it is, and its sound made ready. */
export interface StageHandle { play(slot: TapId): void; ready(): void }

/** The whole frame, `h` of its px tall, at `k` px to its own, its point (x, y) at the box's top left. */
function Frame({ board, art, k, h = FRAME.h, x = 0, y = 0, sparks = "", handle, onTapped, children }: {
  board: TableBoard; art: Art | null; k: number; h?: number; x?: number; y?: number; sparks?: string; handle?: Ref<BoardHandle>; onTapped?: BoardSound["tapped"]; children?: ReactNode;
}) {
  const felt = useRef<HTMLDivElement>(null);
  const { style, ...props } = boardProps(board);
  const framed: VarStyle = { ...style, "--safe-l": `${SAFE}px`, "--safe-r": `${SAFE}px`, height: h, transform: `scale(${k}) translate(${-x}px, ${-y}px)` };
  const boxOf = (el: Element | null): Box => {
    const f = felt.current?.getBoundingClientRect();
    const b = el?.getBoundingClientRect();
    return f && b ? [(b.left - f.left) / k, (b.top - f.top) / k, b.width / k, b.height / k] : [0, 0, 0, 0];
  };
  return (
    <div className="board-frame" {...props} style={framed}>
      <div className="felt" ref={felt}>
        {art ? <BoardArt art={art} u={1} sparks={sparks} handle={handle ?? null} boxOf={boxOf} onTapped={onTapped} /> : null}
        {children}
      </div>
    </div>
  );
}

/** The tile's picture of the widget at the table's upper right: that widget
 *  alone, as it is in `Widget.hero`, in a box of its own. */
function heroOf(art: Art): { art: Art; size: Spot["draw"] } | null {
  const hero = art.widgets.find((w) => w.slot === "R");
  if (!hero) return null;
  const { draw, spark } = spotOf(hero);
  const [w, h] = draw;
  const { live: _live, ...drawn } = hero;
  const alone: Art = { still: [], widgets: [{ ...drawn, parts: hero.parts.filter((p) => p.at === undefined), start: hero.hero ?? hero.start,
    spot: { side: "left", x: w / 2, y: h / 2, draw, hit: draw, spark, solid: false } }] };
  return { art: alone, size: draw };
}
/** The tile's picture of the middle of the table: where a widget has `heroCentre`, all that has a state of its `Widget.hero`'s name is in it. */
function middleOf(art: Art): Art {
  const state = art.widgets.find((w) => w.heroCentre)?.hero;
  if (state === undefined) return art;
  const as = <T extends Pick<Widget, "start" | "states">>(w: T): T => (state in w.states ? { ...w, start: state } : w);
  return { ...art, widgets: art.widgets.map(as), fixtures: (art.fixtures ?? []).map(as) };
}
const nowhere = (): Box => [0, 0, 0, 0];

/** A tile's strip of `board`: the middle of the table and its corner widget, still. */
export function BoardStrip({ board }: { board: TableBoard }) {
  const art = useArt(board);
  const hero = useMemo(() => (art ? heroOf(art) : null), [art]);
  const middle = useMemo(() => (art ? middleOf(art) : null), [art]);
  return (
    <>
      <span className="board-strip"><Frame board={board} art={middle} k={0.42} x={FRAME.w / 2} y={150} /></span>
      {hero ? <span className="board-hero" style={{ width: hero.size[0], height: hero.size[1] }}><BoardArt art={hero.art} u={1} handle={null} boxOf={nowhere} /></span> : null}
    </>
  );
}

/** A widget's button on the stage, `k` px to a unit: its name and its focus.
 *  A pointer's tap is the stage's to place (`spotUnder`), so where two reach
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

/** What a tap at `point` on `stage` plays, `k` px to a unit. */
function spotUnder(stage: Element, art: Art, point: readonly [number, number], k: number): TapId | null {
  const box = (el: Element): Box => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; };
  const middle = stage.querySelector(".board-centre");
  if (!middle) return null;
  const [x, y] = box(middle);
  return playedAt(art, point, {
    widget: ({ slot }) => { const el = stage.querySelector(`.board-slot[data-slot="${slot}"]`); return el && { box: box(el), k }; },
    hops: hopsIn(stage, art, box), middle: [x, y], u: k, least: TOUCH,
  });
}

/** The selected board in the Collection's stage. */
export function BoardStage({ board, view, ref }: { board: TableBoard; view: StageView; ref?: Ref<StageHandle> }) {
  const box = useRef<HTMLDivElement>(null);
  const widgets = useRef<BoardHandle>(null);
  const [size, setSize] = useState<readonly [number, number]>([0, 0]);
  const art = useArt(board);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const read = () => setSize([el.clientWidth, el.clientHeight]);
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const [w, h] = size[0] && size[1] ? size : [FRAME.w, FRAME.h];
  const { k, x } = windowOf(view, [w, h]);
  const tall = Math.max(FRAME.h, h / k);
  // the tap marks keep a size that can be seen however small the table is drawn
  const shape: VarStyle = { background: board.drawn.kind === "art" ? board.drawn.tokens.mat[2] : undefined, "--board-mark": Math.max(1, Math.min(2, 0.9 / k)) };
  const taps = art?.widgets ?? [];
  const under = (e: MouseEvent<HTMLElement>): TapId | null => {
    // a key presses the button it is on, from no place on the stage
    const key = e.type === "click" && e.detail === 0 && e.target instanceof Element ? e.target.closest<HTMLElement>("[data-taps]") : null;
    if (key) return taps.find((w) => w.slot === key.dataset["taps"])?.slot ?? null;
    return art ? spotUnder(e.currentTarget, art, [e.clientX, e.clientY], k) : null;
  };
  const play = (spot: TapId | null) => {
    if (spot && widgets.current?.tap(spot) && taps.some((w) => w.slot === spot)) haptic("board");
  };
  const tap = (e: MouseEvent<HTMLElement>) => play(under(e));
  const sound = useBoardSound(board.id, "collection");
  useImperativeHandle(ref, () => ({ play, ready: () => sound.load() }));
  const down = (e: MouseEvent<HTMLElement>) => {
    const spot = under(e);
    widgets.current?.press(spot);
    // the finger is down before the tap is made: the file sets off a little ahead of its first sound
    if (spot) sound.load();
  };
  const lift = () => { widgets.current?.press(null); };
  return (
    <div ref={box} className="coll-felt coll-stage-space board-stage" data-view={view} style={shape} onClick={tap}
         onPointerDown={down} onPointerUp={lift} onPointerLeave={lift} onPointerCancel={lift}>
      <Frame board={board} art={art} k={k} h={tall} x={x} sparks={taps.map((w) => w.slot).join("")} handle={widgets} onTapped={sound.tapped}>
        <StageGame close={view === "closeUp"} lower={tall - FRAME.h} />
        {taps.map((widget) => <WidgetTap key={widget.slot} widget={widget} k={k} />)}
      </Frame>
    </div>
  );
}
