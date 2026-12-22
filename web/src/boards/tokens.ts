import type { CSSProperties } from "react";
import type { TableBoard } from "./registry";
import type { BoardTokens } from "./types";

/** A board's colours as the custom properties the table's own styles and boards.css read. */
function properties(t: BoardTokens): Record<string, string | number | undefined> {
  return {
    "--felt-1": t.mat[0], "--felt-2": t.mat[1], "--felt-3": t.mat[2],
    "--felt-ink-rgb": t.ink, "--felt-text-dim": t.textDim,
    "--board-pill-a": t.pillAlpha, "--board-surface": t.surface, "--board-vignette": t.vignette,
    "--board-tag": t.tag, "--board-companion-light": t.companionLight, "--board-emblem": t.emblem,
    "--card-back-hi": t.cardBack?.[0], "--card-back-lo": t.cardBack?.[1], "--card-back-edge": t.cardBack?.[2],
    "--board-rail": t.rail?.[0], "--board-rail-hi": t.rail?.[1], "--board-frame": t.rail?.[2],
  };
}

/** What `board` adds to the table's root element: nothing at all for the table as it is. */
export function boardProps(board: TableBoard): { "data-board"?: string; style?: CSSProperties } {
  if (board.drawn.kind !== "art") return {};
  const style = Object.fromEntries(Object.entries(properties(board.drawn.tokens)).filter(([, v]) => v !== undefined));
  return { "data-board": board.id, style: style as CSSProperties };
}
