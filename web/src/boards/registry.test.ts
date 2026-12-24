import { describe, expect, it } from "vitest";
import { BOARDS, BOARD_PRODUCTS, CLASSIC, parseBoard, playable, previewed, productOf } from "./registry";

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

  it("one still being made is no product and is drawn for nobody but the account given it, its art here or not", () => {
    const made = BOARDS.filter((b) => b.sale === "soon");
    expect(made.map((b) => b.id)).toEqual(["teahouse", "moon", "inkwash"]);
    const art = parseBoard("koi").drawn;
    for (const board of made) {
      for (const drawn of [board.drawn, art]) {
        const b = { ...board, drawn };
        expect([playable(b), productOf(b), previewed(b), previewed(b, ["koi"])]).toEqual([false, null, false, false]);
        expect(previewed(b, [b.id])).toBe(drawn.kind !== "undrawn");
      }
      expect(parseBoard(board.id)).toBe(CLASSIC);
    }
  });

  it("sells only boards it can draw", () => {
    expect(BOARD_PRODUCTS).toEqual(["winter", "newyear", "market", "koi"].map((id) => `com.jerryyu.shengji.board.${id}`));
    expect(BOARDS.filter((b) => productOf(b)).every(playable)).toBe(true);
  });

  it("writes on every mat in a colour that reads on all of it", () => {
    const shine = (hex: string) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16) / 255)
      .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((sum, c, n) => sum + c * [0.2126, 0.7152, 0.0722][n], 0);
    for (const { id, drawn } of BOARDS) {
      if (drawn.kind !== "art") continue;
      const { mat, textDim } = drawn.tokens;
      for (const ground of mat) {
        const [dark, light] = [shine(textDim ?? "#b8bfca"), shine(ground)].toSorted((a, b) => a - b);
        expect([id, ground, (light + 0.05) / (dark + 0.05) >= 4]).toEqual([id, ground, true]);
      }
    }
  });

  it("draws lines on every card back that can be told from it", () => {
    const light = (hex: string) => [1, 3, 5].reduce((sum, at) => sum + parseInt(hex.slice(at, at + 2), 16), 0) / 3;
    for (const { drawn } of BOARDS) {
      if (drawn.kind !== "art" || !drawn.tokens.cardBack) continue;
      // the lines are white unless a board names its own
      expect(light(drawn.tokens.cardBack[0]) < 160 || !!drawn.tokens.cardBackLine).toBe(true);
    }
  });
});
