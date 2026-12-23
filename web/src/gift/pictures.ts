// Every picture of the gift, made once, and whether they are all here to be drawn.
import boardSrc from "./art/board.webp";
import type { Drawn } from "./art/cut";
import { HEAPS, LID, PARTS, pictureOf } from "./art/scene";
import type { Part } from "./art/scene";

export interface Picture extends Part { src: string }
/** The board that rises out: the middle of the real table. */
export const BOARD: Picture = { id: "board", box: [35, 21, 250, 142.3], svg: "", src: boardSrc, hidden: true };
export const PICTURES: readonly Picture[] = PARTS.map((p) => ({ ...p, src: p.canvas ? "" : pictureOf(p) }));

async function decoded(src: string): Promise<HTMLImageElement> {
  const img = new Image();
  img.src = src;
  // an older WebKit may refuse to decode a drawing that it has and can draw
  await img.decode().catch((e: unknown) => { if (!img.complete || img.naturalWidth === 0) throw e; });
  return img;
}
/** What the lid and its snow are cut from (art/cut.ts). */
export async function loadDrawn(): Promise<Drawn> {
  const [lid, near, far] = await Promise.all([LID, ...HEAPS].map((d) => decoded(pictureOf(d))));
  return { lid, heaps: [near, far] };
}

/** Whether every picture arrived and can be drawn at once. */
export async function loadPictures(): Promise<boolean> {
  try {
    await Promise.all([loadDrawn(), ...[BOARD, ...PICTURES].filter((p) => !p.canvas).map(({ src }) => decoded(src))]);
    return true;
  } catch {
    return false;
  }
}
