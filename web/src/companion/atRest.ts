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

/** A rect drawn inside a flying wrapper (`wrap`, itself when `self`),
 *  where it will be once the wrapper's transform is gone: the wrapper's own
 *  box at its laid-out size, and anything inside it carried back with it.
 *  Any affine transform (a move, a scale, a turn) about its transform-origin
 *  is undone; a rect with none, or one that cannot be undone, is as drawn. */
function landed(wrap: HTMLElement, self: boolean, r: Rect, box: Rect): Rect {
  const cs = getComputedStyle(wrap);
  const m = /^matrix\(([^)]+)\)$/.exec(cs.transform ?? "");
  if (!m) return r;
  const [a, b, c, d, tx, ty] = m[1].split(",").map((n) => Number(n.trim()));
  const det = a * d - b * c;
  if (![a, b, c, d, tx, ty].every(Number.isFinite) || Math.abs(det) < 1e-6) return r;
  if (a === 1 && b === 0 && c === 0 && d === 1 && tx === 0 && ty === 0) return r;
  // laid-out size (no transform), else the drawn box scaled back
  const w = wrap.offsetWidth || box.w / Math.max(1e-6, Math.hypot(a, b));
  const h = wrap.offsetHeight || box.h / Math.max(1e-6, Math.hypot(c, d));
  const [ox, oy] = (cs.transformOrigin || `${w / 2}px ${h / 2}px`).split(" ").map((v) => parseFloat(v));
  const O = { x: Number.isFinite(ox) ? ox : w / 2, y: Number.isFinite(oy) ? oy : h / 2 };
  // the drawn centre is the origin plus the turned and scaled centre, moved
  const C = { x: w / 2 - O.x, y: h / 2 - O.y };
  const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
  const p0 = { x: cx - O.x - (a * C.x + c * C.y) - tx, y: cy - O.y - (b * C.x + d * C.y) - ty };
  if (self) return { x: p0.x, y: p0.y, w, h };
  // a point drawn at q lands at p0 + O + inverse(q - t - p0 - O)
  const back = (qx: number, qy: number) => {
    const vx = qx - tx - p0.x - O.x, vy = qy - ty - p0.y - O.y;
    return { x: p0.x + O.x + (d * vx - c * vy) / det, y: p0.y + O.y + (-b * vx + a * vy) / det };
  };
  const pts = [back(r.x, r.y), back(r.x + r.w, r.y), back(r.x, r.y + r.h), back(r.x + r.w, r.y + r.h)];
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  return { x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) };
}
