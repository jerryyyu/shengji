import { describe, expect, it, vi } from "vitest";
import type { GameState } from "../protocol";
import type { BoardRound } from "../telemetry";
import { BoardUsage } from "./usage";

const at = (phase: string, room = "AB", more: object = {}) =>
  ({ room, phase, round_result: phase === "round_end" ? {} : null, ...more }) as unknown as GameState;

describe("the board's round of taps", () => {
  it("counts by slot and is sent once at the round's end", () => {
    const send = vi.fn<(r: BoardRound) => void>();
    const usage = new BoardUsage(send);
    usage.drew("newyear");
    usage.observe(at("play"));
    usage.count("R"); usage.count("R"); usage.count("E");
    usage.observe(at("round_end"));
    usage.observe(at("round_end"));
    expect(send.mock.calls).toEqual([[{ board: "newyear", top: 1, right: 2, floor: 0, left: 0 }]]);
    usage.observe(at("play"));
    usage.observe(at("round_end"));
    expect(send).toHaveBeenLastCalledWith({ board: "newyear", top: 0, right: 0, floor: 0, left: 0 });
  });

  it("a table with no widgets sends nothing; a new table or viewer starts at zero", () => {
    const send = vi.fn<(r: BoardRound) => void>();
    const usage = new BoardUsage(send);
    usage.observe(at("play"));
    usage.observe(at("round_end"));
    expect(send).not.toHaveBeenCalled();
    usage.drew("newyear");
    usage.count("R");
    usage.observe(at("play", "CD"));
    usage.count("R");
    usage.sessionChanged();
    usage.count("E");
    usage.observe(at("round_end", "CD"));
    expect(send).toHaveBeenCalledWith({ board: "newyear", top: 1, right: 0, floor: 0, left: 0 });
  });
});
