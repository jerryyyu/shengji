// Every table board, in Collection order. A new board is one entry here
// (its id and sale mirrored in the server's `boards.BOARDS`, held equal by
// server/tests/test_boards.py) and its art module.
import { INKWASH, KOI, MARKET, MOON, NEWYEAR, TEAHOUSE, WINTER } from "./art/palettes";
import type { Board, BoardArt, BoardTokens, Drawn } from "./types";

const TABLE: Drawn = { kind: "table", load: () => import("./art/classic") };
const drawn = (tokens: BoardTokens, load: () => Promise<{ default: BoardArt }>): Drawn => ({ kind: "art", tokens, load });

const LIST = [
  { id: "classic", sale: "free", names: { en: "Classic Felt", zh: "经典绿毡", hant: "經典綠氈" }, drawn: TABLE },
  { id: "parlour", sale: "sold", names: { en: "Winter Pines", zh: "雪夜松林", hant: "雪夜松林" }, drawn: drawn(WINTER, () => import("./art/winter")) },
  { id: "newyear", sale: "sold", names: { en: "New Year Courtyard", zh: "新春院子", hant: "新春院子" }, drawn: drawn(NEWYEAR, () => import("./art/newyear")) },
  { id: "market", sale: "sold", names: { en: "Night Market", zh: "夜市", hant: "夜市" }, drawn: drawn(MARKET, () => import("./art/market")) },
  { id: "koi", sale: "sold", names: { en: "Koi Garden", zh: "锦鲤池", hant: "錦鯉池" }, drawn: drawn(KOI, () => import("./art/koi")) },
  { id: "teahouse", sale: "soon", names: { en: "Teahouse", zh: "茶馆", hant: "茶館" }, drawn: drawn(TEAHOUSE, () => import("./art/teahouse")) },
  { id: "moon", sale: "soon", names: { en: "Moon Rooftop", zh: "中秋屋顶", hant: "中秋屋頂" }, drawn: drawn(MOON, () => import("./art/moon")) },
  { id: "inkwash", sale: "soon", names: { en: "Ink-wash Mountains", zh: "水墨山水", hant: "水墨山水" }, drawn: drawn(INKWASH, () => import("./art/inkwash")) },
] as const satisfies readonly Board[];

export type BoardId = (typeof LIST)[number]["id"];
export type TableBoard = Board & { id: BoardId };

export const BOARDS: readonly TableBoard[] = LIST;
export const CLASSIC: TableBoard = LIST[0];

/** Whether `raw` names a board. */
export const isBoard = (raw: unknown): raw is BoardId => BOARDS.some((b) => b.id === raw);

/** Whether `b` is one still being made that the server gives this account to
 *  look at (`previews`, its `boards_preview`), and its art is here. */
export const previewed = (b: TableBoard, previews: readonly string[] = []): boolean =>
  b.sale === "soon" && b.drawn.kind !== "undrawn" && previews.includes(b.id);

/** Whether this client can put `b` in use: on offer, and with its art here. */
export const playable = (b: TableBoard): boolean => b.sale !== "soon" && b.drawn.kind !== "undrawn";

/** The last part of a board's product id where it is not the board's own id
 *  (the server's `boards.PRODUCT_NAMES`). */
const PRODUCT_NAMES: Partial<Record<BoardId, string>> = { parlour: "winter" };

/** The App Store product that sells `b`; null for one not sold (a board
 *  whose art this client lacks included). */
export const productOf = (b: TableBoard): string | null =>
  b.sale === "sold" && playable(b) ? `com.jerryyu.shengji.board.${PRODUCT_NAMES[b.id] ?? b.id}` : null;

/** The board an id draws here: Classic for none, for one this client does
 *  not know (a newer server's) or has no art for, and for one still being
 *  made that is not among `previews`. */
export const parseBoard = (raw: unknown, previews?: readonly string[]): TableBoard =>
  BOARDS.find((b) => b.id === raw && (playable(b) || previewed(b, previews))) ?? CLASSIC;

export const BOARD_PRODUCTS: readonly string[] = BOARDS.map(productOf).filter((p) => p !== null);
