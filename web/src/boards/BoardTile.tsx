// A board on its Collection tile: the middle of its table, unlit until it is
// the one on the stage, with the widget at its upper right in the lower left
// corner and its card back in the lower right one; Classic Felt's lamp hangs over it. A tap
// plays the board's own lights once, by the table's runner; at rest, off the
// screen and on a hidden page nothing here moves.
import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import type { Ref } from "react";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import { Frame } from "./BoardStage";
import { WidgetRunner, movesOf } from "./runner";
import type { TableBoard } from "./registry";
import { FRAME } from "./slots";
import { tileOf } from "./tile";
import type { TileArt } from "./tile";
import { boardProps } from "./tokens";
import type { Act, BoardArt as Art, Box } from "./types";
import { useArt } from "./useArt";

const CARDS = ["card0", "card1", "card2"] as const;
/** A tile's cards lift. Px of a card 60 by 84. */
const LIFT: Act = { ms: 500, ease: "cubic-bezier(0.3, 0.7, 0.3, 1)", rows: { deck: [[0, "translateY(0px) rotate(0deg)"], [200, "translateY(-10px) rotate(4deg)"], [500, "translateY(0px) rotate(0deg)"]] } };
const nowhere = (): Box => [0, 0, 0, 0];

/** What hangs over the middle: Classic Felt's lamp. The other boards light theirs from the art itself. */
const hungIn = (board: TableBoard, tile: TileArt | null, look: "rest" | "lit"): Art | undefined => (board.drawn.kind === "table" ? tile?.hung?.[look] : undefined);
/** A widget on its own beside the table's middle, in the box `place` styles. */
function Toy({ place, art, handle }: { place: string; art: Art | undefined; handle: Ref<BoardHandle> }) {
  return art ? <span className={place} aria-hidden="true"><BoardArt art={art} u={1} handle={handle} boxOf={nowhere} /></span> : null;
}

/** `lit`: it is the one on the stage. `moment` counts its taps, 0 for a tile that is not. */
export function BoardTilePicture({ board, lit, moment }: { board: TableBoard; lit: boolean; moment: number }) {
  const art = useArt(board);
  const tile = useMemo(() => (art ? tileOf(art) : null), [art]);
  const middle = useRef<BoardHandle>(null);
  const corner = useRef<BoardHandle>(null);
  const top = useRef<BoardHandle>(null);
  const deck = useRef<WidgetRunner>(null);
  const cards = useRef<HTMLSpanElement>(null);
  const onScreen = useRef(typeof IntersectionObserver === "undefined");
  const classic = board.drawn.kind === "table";
  const look = lit || classic ? "lit" : "rest";

  useLayoutEffect(() => {
    const runner = new WidgetRunner(movesOf({ act: LIFT }), [], {
      part: (id) => cards.current?.querySelector<HTMLElement>(`[data-card="${id}"]`) ?? null,
      place: () => ({ felt: nowhere(), centre: [0, 0], window: () => [0, 0] }), middleOf: () => [0, 0], spark: () => {},
    });
    deck.current = runner;
    return () => { runner.settle(); };
  }, []);

  useEffect(() => {
    const stop = () => { for (const { current } of [middle, corner, top, deck]) current?.settle(); };
    const hidden = () => { if (document.visibilityState === "hidden") stop(); };
    document.addEventListener("visibilitychange", hidden);
    const box = cards.current?.parentElement;
    const watch = typeof IntersectionObserver === "undefined" || !box ? null : new IntersectionObserver((all) => {
      onScreen.current = all[all.length - 1].isIntersecting;
      if (!onScreen.current) stop();
    });
    if (box) watch?.observe(box);
    return () => { document.removeEventListener("visibilitychange", hidden); watch?.disconnect(); };
  }, []);

  // before the tile is drawn lit, so its first frame is the dark one the act begins with
  useLayoutEffect(() => {
    for (const { current } of [middle, corner, top, deck]) current?.settle();
    if (moment === 0 || !tile || !onScreen.current || document.visibilityState === "hidden") return;
    for (const [{ current }, slot] of [[middle, tile.slot], [top, tile.slot], [corner, "R"]] as const) current?.tap(slot);
    deck.current?.tap();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a tap plays it, not its art's arrival
  }, [moment]);

  return (
    <>
      <span className="board-strip"><Frame board={board} art={tile ? tile[look] : null} k={0.45} x={FRAME.w / 2} y={150} handle={middle} /></span>
      <Toy place="board-toy" art={tile?.toy?.[look]} handle={corner} />
      <Toy place="board-hung" art={hungIn(board, tile, look)} handle={top} />
      <span className="board-deck" ref={cards} aria-hidden="true" {...boardProps(board)}>
        <span data-card="deck">{CARDS.map((id) => <span key={id} data-card={id} className="card back" />)}</span>
      </span>
    </>
  );
}
