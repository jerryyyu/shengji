import { describe, expect, it } from "vitest";
import { BOARDS, BOARD_PRODUCTS, CLASSIC, parseBoard, playable, productOf } from "./registry";

describe("the board registry", () => {
  it("opens on Classic, the table as it is, and names every board once in each language", () => {
    expect(BOARDS[0]).toBe(CLASSIC);
    expect(CLASSIC).toMatchObject({ id: "classic", sale: "free", drawn: { kind: "table" } });
    expect(new Set(BOARDS.map((b) => b.id)).size).toBe(BOARDS.length);
    for (const { names } of BOARDS) expect(names.en && names.zh && names.hant).toBeTruthy();
  });

  it("a board this client cannot draw, or does not know, is Classic", () => {
    for (const raw of ["moon", "teahouse", "a-later-board", "constructor", "", null, undefined, 3]) {
      expect(parseBoard(raw)).toBe(CLASSIC);
    }
    for (const id of ["parlour", "newyear", "market", "koi"]) expect(parseBoard(id).id).toBe(id);
  });

  it("sells only boards it can draw", () => {
    expect(BOARD_PRODUCTS).toEqual(["winter", "newyear", "market", "koi"].map((id) => `com.jerryyu.shengji.board.${id}`));
    expect(BOARDS.filter((b) => productOf(b)).every(playable)).toBe(true);
  });
});
