// The small spark beside each widget that says "this one can be tapped", and
// when it has said it often enough: after a few taps on that widget, or a
// number of tables on that board. Kept on this device; a store that cannot
// be read leaves the sparks on.
import type { BoardId } from "./registry";
import type { SlotId } from "./types";

const KEY = "shengji.boardCues";
/** Taps on a widget, and tables on its board, after which its spark is gone. */
export const LEARNED_TAPS = 3;
export const LEARNED_TABLES = 10;

/** One board's counts: tables sat at, and taps by slot. */
type Counts = { tables?: number } & Partial<Record<SlotId, number>>;
type Kept = Partial<Record<BoardId, Counts>>;

function read(): Kept {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return kept !== null && typeof kept === "object" ? kept : {};
  } catch {
    return {};
  }
}

function count(board: BoardId, what: SlotId | "tables", most: number): void {
  const kept = read();
  const counts = kept[board] ?? {};
  const n = counts[what] ?? 0;
  if (n >= most) return;
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...kept, [board]: { ...counts, [what]: n + 1 } }));
  } catch { /* the sparks stay */ }
}

export const tapped = (board: BoardId, slot: SlotId): void => count(board, slot, LEARNED_TAPS);

let last = "";
/** You are at table `room` with this board: counted once, however often the table is drawn again. */
export function satAt(board: BoardId, room: string): void {
  const table = `${board}/${room}`;
  if (table === last) return;
  last = table;
  count(board, "tables", LEARNED_TABLES + 1);
}

/** Whether the widget in `slot` still shows its spark. */
export function sparked(board: BoardId, slot: SlotId): boolean {
  const counts = read()[board] ?? {};
  return (counts.tables ?? 0) <= LEARNED_TABLES && (counts[slot] ?? 0) < LEARNED_TAPS;
}
