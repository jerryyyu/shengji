import { afterEach, describe, expect, it, vi } from "vitest";
import { BOARDS, BOARD_PRODUCTS, CLASSIC, parseBoard, playable, productOf } from "./registry";

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

describe("the board registry", () => {
  it("opens on Classic, the table as it is, and names every board once in each language", () => {
    expect(BOARDS[0]).toBe(CLASSIC);
    expect(CLASSIC).toMatchObject({ id: "classic", sale: "free", drawn: { kind: "table" } });
    expect(new Set(BOARDS.map((b) => b.id)).size).toBe(BOARDS.length);
    for (const { names } of BOARDS) expect(names.en && names.zh && names.hant).toBeTruthy();
  });

  it("a board this client cannot draw, or does not know, is Classic", () => {
    for (const raw of ["market", "teahouse", "a-later-board", "constructor", "", null, undefined, 3]) {
      expect(parseBoard(raw)).toBe(CLASSIC);
    }
    expect(parseBoard("newyear").id).toBe("newyear");
  });

  it("sells only boards it can draw", () => {
    expect(BOARD_PRODUCTS).toEqual(["com.jerryyu.shengji.board.newyear"]);
    expect(BOARDS.filter((b) => productOf(b)).every(playable)).toBe(true);
  });

  it("without the test flag no paid board can be drawn, bought or put in use", async () => {
    vi.stubEnv("VITE_BOARD_STAND_IN", "");
    vi.resetModules();
    const served = await import("./registry");
    expect(served.BOARDS.filter(served.playable).map((b) => b.id)).toEqual(["classic"]);
    expect(served.BOARD_PRODUCTS).toEqual([]);
    expect(served.parseBoard("newyear")).toBe(served.CLASSIC);
  });
});
