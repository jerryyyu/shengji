import type { CSSProperties } from "react";
import type { TableBoard } from "./registry";
import type { BoardTokens } from "./types";

/** An element's style with custom properties beside the standard ones. */
export type VarStyle = CSSProperties & Record<`--${string}`, string | number | undefined>;

/** A board's colours as the custom properties the table's own styles and
 *  boards.css read; one it leaves out is undefined, which sets nothing. */
function properties(t: BoardTokens): VarStyle {
  const [backHi, backLo, backEdge] = t.cardBack ?? [];
  const [rail, railHi, body] = t.rail ?? [];
  return {
    "--felt-1": t.mat[0], "--felt-2": t.mat[1], "--felt-3": t.mat[2], "--felt-ink-rgb": t.ink, "--felt-text-dim": t.textDim,
    "--board-pill-a": t.pillAlpha, "--board-surface": t.surface, "--board-vignette": t.vignette,
    "--board-tag": t.tag, "--board-emblem": t.emblem, "--board-companion-light": t.companionLight,
    "--card-back-hi": backHi, "--card-back-lo": backLo, "--card-back-edge": backEdge,
    "--board-rail": rail, "--board-rail-hi": railHi, "--board-frame": body,
  };
}

/** What `board` adds to the table's root element: nothing at all for the table as it is. */
export const boardProps = (board: TableBoard): { "data-board"?: string; style?: VarStyle } =>
  board.drawn.kind === "art" ? { "data-board": board.id, style: properties(board.drawn.tokens) } : {};
