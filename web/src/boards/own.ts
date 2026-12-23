// The board this device's player sees. It is the account's own view: no
// message to a table, a room or another player carries it.
import type { AuthState, AuthUser } from "../auth";
import { keptChoice } from "../companion/kept";
import { CLASSIC, parseBoard } from "./registry";
import type { TableBoard } from "./registry";

export const OWN_BOARD_KEY = "shengji.ownBoard";
/** The signed-in account's board, kept for the tables the device serves itself. */
const kept = keptChoice(OWN_BOARD_KEY, (raw) => parseBoard(raw).id);

export const loadOwnBoard = kept.load;
export const ownBoardSaved = kept.saved;

/** Whether this viewer is shown the boards: the server's word for the
 *  account, or for everyone. */
export function boardsShown(state: AuthState): boolean {
  return state.boards === true || (state.status === "in" && state.user?.features?.boards === true);
}

/** Whether this viewer's Classic Felt has its lamp and deck: with the boards,
 *  or by the server's word for everyone. */
export const classicDressed = (state: AuthState): boolean => state.classic === true || boardsShown(state);

/** Keeps the board of an account the server has just confirmed. Classic is
 *  kept as nothing, so an account that never chose one stores nothing. */
export function rememberOwnBoard(user: AuthUser): void {
  const board = user.features?.boards === true ? parseBoard(user.board) : CLASSIC;
  if (board === CLASSIC) forgetOwnBoard();
  else if (kept.value() !== board.id) kept.remember(board.id);
}

/** A confirmed sign-out, or an account back on Classic: the kept board goes. */
export function forgetOwnBoard(): void {
  if (!kept.empty()) kept.forget();
}

/** The board in use: the signed-in account's; with no account loaded the
 *  one kept on the device (a bundled offline page); Classic for a guest. */
export function ownBoard(state: AuthState): TableBoard {
  if (state.status === "in" && state.user) {
    return state.user.features?.boards === true ? parseBoard(state.user.board) : CLASSIC;
  }
  return parseBoard(kept.value());
}
