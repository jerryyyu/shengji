// Every picture of the gift, made once, and whether they are all here to be drawn.
import boardSrc from "./art/board.webp";
import { PARTS, pictureOf } from "./art/scene";
import type { Part } from "./art/scene";

export interface Picture extends Part { src: string }
/** The board that rises out: the middle of the real table. */
export const BOARD: Picture = { id: "board", box: [35, 21, 250, 142.3], svg: "", src: boardSrc, hidden: true };
export const PICTURES: readonly Picture[] = PARTS.map((p) => ({ ...p, src: pictureOf(p) }));

/** Whether every picture arrived and can be drawn at once. */
export async function loadPictures(): Promise<boolean> {
  try {
    await Promise.all([BOARD, ...PICTURES].map(({ src }) => {
      const img = new Image();
      img.src = src;
      return img.decode();
    }));
    return true;
  } catch {
    return false;
  }
}
