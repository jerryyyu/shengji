import { useAuth } from "../auth";
import { classicDressed, ownBoard } from "./own";
import type { TableBoard } from "./registry";

/** The board this viewer's tables are drawn on. */
export const useBoard = (): TableBoard => ownBoard(useAuth());

/** The board whose art this viewer's tables draw; null for a table with none. */
export function useDressed(): TableBoard | null {
  const auth = useAuth();
  const board = ownBoard(auth);
  return board.drawn.kind === "art" || (board.drawn.kind === "table" && classicDressed(auth)) ? board : null;
}
