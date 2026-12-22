// What the table's board reports to telemetry: at each round end, the taps
// its widgets answered since the round before, by slot. Counts only; nothing
// is sent per tap, and a board with no widgets reports nothing. Kept with the
// page's game state like the companions' (`companion/usage.ts`): a new
// table, leaving it and a session change start the counts again.
import { onSessionChange } from "../home/session";
import type { GameState } from "../protocol";
import { telemetry } from "../telemetry";
import type { BoardRound } from "../telemetry";
import type { BoardId } from "./registry";
import type { SlotId } from "./types";

const FIELD = { E: "top", R: "right", F: "floor", L: "left" } as const satisfies Record<SlotId, keyof BoardRound>;
const zero = () => ({ top: 0, right: 0, floor: 0, left: 0 });

export class BoardUsage {
  private counts = zero();
  /** The board with widgets the table last drew. */
  private board: BoardId | null = null;
  private room: string | null = null;
  private atEnd = false;
  private readonly send: (round: BoardRound) => void;

  constructor(send: (round: BoardRound) => void) {
    this.send = send;
  }

  /** The table drew `board`, whose widgets can be tapped; null once it draws none. */
  drew(board: BoardId | null): void {
    if (board !== this.board) this.counts = zero();
    this.board = board;
  }

  count(slot: SlotId): void {
    if (this.room !== null) this.counts[FIELD[slot]] += 1;
  }

  /** Each game state the page receives (null off the table). */
  observe(state: GameState | null): void {
    try {
      if (state?.room !== this.room) {
        this.counts = zero();
        this.room = state?.room ?? null;
        this.atEnd = state?.phase === "round_end";
      }
      if (!state || state.joining_you === true) return;
      if (state.phase === "round_end" && state.round_result != null && !this.atEnd) {
        const counts = this.counts;
        this.counts = zero();
        if (this.board !== null) this.send({ board: this.board, ...counts });
      }
      this.atEnd = state.phase === "round_end";
    } catch {
      /* telemetry never breaks the table */
    }
  }

  sessionChanged(): void {
    this.counts = zero();
  }
}

export const boardUsage = new BoardUsage((round) => telemetry.boardRound(round));
onSessionChange(() => boardUsage.sessionChanged());
