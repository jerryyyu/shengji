// What a table draws from files of their own; a game goes on without any of them.
import { optional } from "../optional";

/** The art and widgets of the board in use, loaded only at a table drawn on one. */
export const TableBoard = optional(() => import("../boards/TableBoard"));
/** The debug overlay, loaded on its first open, so a player's page never carries it. */
export const XrayPanel = optional(() => import("./XrayPanel"));
