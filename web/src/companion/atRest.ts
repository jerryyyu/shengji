// Where things on the felt will rest, measured while they still move.
import type { Rect } from "./seatZones";

/** `r`, the drawn box of `e`, where it will be once nothing moves; `boxOf`
 *  measures an element in the same frame. Played cards (and their LEAD /
 *  WINS label) fly in as a `transform` of their wrapper. A nameplate is
 *  centred by a `transform`, which is part of its place, and the watch
 *  screen slides it to a new seat by `translate`. */
export function atRest(e: Element, r: Rect, boxOf: (e: Element) => Rect): Rect {
  const flying = e.closest<HTMLElement>(".trick-play");
  if (flying) return landed(flying, e === flying, r, boxOf(flying));
  const plate = e.closest(".opponent");
  if (!plate) return r;
  const { translate } = getComputedStyle(plate);
  const [dx = 0, dy = 0] = translate && translate !== "none" ? translate.split(" ").map(parseFloat) : [];
  return { ...r, x: r.x - dx, y: r.y - dy };
}

/** The affine transform `el` is drawn by, null for none or one that cannot be undone. */
function matrixOf(el: Element): number[] | null {
  const m = /^matrix\(([^)]+)\)$/.exec(getComputedStyle(el).transform);
  const v = m ? m[1].split(",").map(Number) : [];
  if (v.length !== 6 || !v.every(Number.isFinite) || v.join() === "1,0,0,1,0,0") return null;
  return Math.abs(v[0] * v[3] - v[1] * v[2]) < 1e-6 ? null : v;
}

/** The point a box `w` by `h` turns about, from its corner: its middle unless the page says otherwise. */
function originOf(el: Element, w: number, h: number): [number, number] {
  const [x, y] = getComputedStyle(el).transformOrigin.split(" ").map(parseFloat);
  return [Number.isFinite(x) ? x : w / 2, Number.isFinite(y) ? y : h / 2];
}

/** A rect drawn inside a flying wrapper (`wrap`, itself when `self`),
 *  where it will be once the wrapper's transform is gone: the wrapper's own
 *  box at its laid-out size, and anything inside it carried back with it.
 *  Any affine transform (a move, a scale, a turn) about its transform-origin
 *  is undone; a rect with none, or one that cannot be undone, is as drawn. */
function landed(wrap: HTMLElement, self: boolean, r: Rect, box: Rect): Rect {
  const m = matrixOf(wrap);
  if (!m) return r;
  const [a, b, c, d, tx, ty] = m;
  const det = a * d - b * c;
  // laid-out size (no transform), else the drawn box scaled back
  const w = wrap.offsetWidth || box.w / Math.max(1e-6, Math.hypot(a, b));
  const h = wrap.offsetHeight || box.h / Math.max(1e-6, Math.hypot(c, d));
  const [ox, oy] = originOf(wrap, w, h);
  // the drawn centre is the origin plus the turned and scaled centre, moved
  const C = { x: w / 2 - ox, y: h / 2 - oy };
  const x0 = box.x + box.w / 2 - ox - (a * C.x + c * C.y) - tx;
  const y0 = box.y + box.h / 2 - oy - (b * C.x + d * C.y) - ty;
  if (self) return { x: x0, y: y0, w, h };
  // a point drawn at q lands at (x0, y0) + O + inverse(q - t - (x0, y0) - O)
  const back = (qx: number, qy: number) => {
    const vx = qx - tx - x0 - ox, vy = qy - ty - y0 - oy;
    return { x: x0 + ox + (d * vx - c * vy) / det, y: y0 + oy + (-b * vx + a * vy) / det };
  };
  const pts = [back(r.x, r.y), back(r.x + r.w, r.y), back(r.x, r.y + r.h), back(r.x + r.w, r.y + r.h)];
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  return { x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) };
}
