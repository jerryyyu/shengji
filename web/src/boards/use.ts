import { useAuth } from "../auth";
import { ownBoard } from "./own";
import type { TableBoard } from "./registry";

/** The board this viewer's tables are drawn on. */
export const useBoard = (): TableBoard => ownBoard(useAuth());
