// Where the home felt's figure may walk and stand. It walks anywhere on the
// felt but the hands (the felt's cards and win tag pass over it), and it
// stands only where nothing lies: off the hands, the places played cards lie
// and gather before they are swept, and the win tag. The felt is
// cut into square cells; a cell is walkable (or one to stand in) when the
// figure, its feet anywhere in that cell, stays inside the felt and clear of
// those boxes, so a walk is clear wherever every cell it crosses is
// walkable. Walkable cells joined by a side make a region; the figure keeps
// to the largest, and a tap anywhere walks it, around the hands, to the cell
// of that region it may stand in nearest the tap.

/** A box on the felt, in px from its top-left corner. */
export interface Box { x0: number; y0: number; x1: number; y1: number }
/** A point on the felt, in px from its top-left corner. */
export interface Pt { x: number; y: number }

/** What the figure keeps off on a felt: `off` it never covers (the hands), `cards` it may pass under but never
 *  stands on (where played cards lie, the win tag). */
export interface Ground { off: Box[]; cards: Box[] }

/** How far over its box a figure reaches as it hops, walks and fidgets, as a share of its size. */
export const REACH = 0.2;

export interface Area {
  w: number; h: number; size: number; cell: number; cols: number; rows: number;
  /** Each cell's walkable region (its index into `regions`), or -1 where the figure may not walk. */
  region: Int32Array;
  /** Whether the figure may stand in each cell (walkable, and clear of every card that lies there). */
  stand: Uint8Array;
  /** How many cells each region has. */
  regions: number[];
  /** The region the figure keeps to, and its spot there (its feet). */
  home: number; rest: Pt;
}

/** The figure's own box when its feet are at the origin: as wide as it is, a little wider for its fidgets, and
 *  as tall as it reaches when it hops. */
export function figureBox(size: number, gap: number): Box {
  const side = size / 2 + size * 0.05 + gap;
  return { x0: -side, y0: -size * (1 + REACH) - gap, x1: side, y1: gap };
}

/** The felt `w` by `h` with `ground` kept for a figure `size` px wide, or null when it has nowhere to stand. */
export function freeArea(w: number, h: number, ground: Ground, size: number): Area | null {
  const gap = Math.max(3, Math.round(w * 0.01));
  const cell = Math.max(2, Math.round(size / 10));
  const cols = Math.floor(w / cell), rows = Math.floor(h / cell);
  if (cols < 1 || rows < 1) return null;
  const fig = figureBox(size, gap);
  // a cell is clear of a box when its centre is a half cell clear of the box grown by the figure, so any point in it is
  const m = cell / 2;
  const grow = (b: Box): Box => ({ x0: b.x0 - fig.x1 - m, y0: b.y0 - fig.y1 - m, x1: b.x1 - fig.x0 + m, y1: b.y1 - fig.y0 + m });
  const off = ground.off.map(grow), cards = ground.cards.map(grow);
  const hit = (bs: readonly Box[], x: number, y: number) => bs.some((b) => x > b.x0 && x < b.x1 && y > b.y0 && y < b.y1);
  const lo = { x: -fig.x0 + m, y: -fig.y0 + m }, hi = { x: w - fig.x1 - m, y: h - fig.y1 - m };
  const region = new Int32Array(cols * rows).fill(-2);
  const stand = new Uint8Array(cols * rows);
  for (let r = 0; r < rows; r++) {
    const y = (r + 0.5) * cell;
    for (let c = 0; c < cols; c++) {
      const x = (c + 0.5) * cell;
      if (x < lo.x || x > hi.x || y < lo.y || y > hi.y || hit(off, x, y)) { region[r * cols + c] = -1; continue; }
      stand[r * cols + c] = hit(cards, x, y) ? 0 : 1;
    }
  }
  const regions: number[] = [];
  const queue = new Int32Array(cols * rows);
  for (let i = 0; i < region.length; i++) {
    if (region[i] !== -2) continue;
    const id = regions.length;
    let head = 0, tail = 0, n = 0;
    region[i] = id; queue[tail++] = i;
    while (head < tail) {
      const k = queue[head++];
      const c = k % cols, r = (k - c) / cols;
      n += stand[k];
      for (const [dc, dr] of SIDES) {
        const cc = c + dc, rr = r + dr;
        if (cc < 0 || rr < 0 || cc >= cols || rr >= rows) continue;
        const j = rr * cols + cc;
        if (region[j] === -2) { region[j] = id; queue[tail++] = j; }
      }
    }
    regions.push(n);
  }
  // the region with the most ground to stand on; none at all, and it is not drawn
  const home = regions.reduce((a, n, i) => (n > regions[a] ? i : a), 0);
  if (!regions.length || regions[home] === 0) return null;
  const area: Area = { w, h, size, cell, cols, rows, region, stand, regions, home, rest: { x: 0, y: 0 } };
  area.rest = restSpot(area);
  return area;
}

const SIDES = [[1, 0], [-1, 0], [0, 1], [0, -1]] as const;
/** The share of the felt's height at its foot, and the half width about its middle, its spot keeps to and off. */
const LOW = 0.35, MIDDLE = 0.17;

const centre = (a: Area, k: number): Pt => {
  const c = k % a.cols;
  return { x: (c + 0.5) * a.cell, y: ((k - c) / a.cols + 0.5) * a.cell };
};
const cellOf = (a: Area, p: Pt): number => {
  const c = Math.min(a.cols - 1, Math.max(0, Math.floor(p.x / a.cell)));
  const r = Math.min(a.rows - 1, Math.max(0, Math.floor(p.y / a.cell)));
  return r * a.cols + c;
};
const inside = (a: Area, p: Pt) => p.x >= 0 && p.y >= 0 && p.x < a.cols * a.cell && p.y < a.rows * a.cell;
const standable = (a: Area, k: number) => a.region[k] === a.home && a.stand[k] === 1;

/** Whether the figure may walk with its feet at `p`, in its region. */
export function walksAt(a: Area, p: Pt): boolean {
  return inside(a, p) && a.region[cellOf(a, p)] === a.home;
}

/** Whether the figure may stand with its feet at `p`, in its region and on no card. */
export function standsAt(a: Area, p: Pt): boolean {
  return inside(a, p) && standable(a, cellOf(a, p));
}

/** Whether the figure may stand in both the felt's left and its right two fifths. */
export function bothSides(a: Area): boolean {
  let left = false, right = false;
  for (let k = 0; k < a.region.length && !(left && right); k++) {
    if (!standable(a, k)) continue;
    const { x } = centre(a, k);
    left ||= x < a.w * 0.4;
    right ||= x > a.w * 0.6;
  }
  return left && right;
}

/** Its spot, on your side of the felt beside your hand: of the cells it may stand in with its feet in the
 *  felt's lowest `LOW` and off the middle `MIDDLE` (under your plays), the one farthest from any it may not, and
 *  of those the lowest, then the one nearest the felt's middle across; else the same of all it may stand in. */
function restSpot(a: Area): Pt {
  const n = a.region.length;
  const depth = new Int32Array(n).fill(-1);
  const queue = new Int32Array(n);
  let head = 0, tail = 0;
  for (let k = 0; k < n; k++) {
    if (!standable(a, k)) continue;
    const c = k % a.cols, r = (k - c) / a.cols;
    const edge = SIDES.some(([dc, dr]) => {
      const cc = c + dc, rr = r + dr;
      return cc < 0 || rr < 0 || cc >= a.cols || rr >= a.rows || !standable(a, rr * a.cols + cc);
    });
    if (edge) { depth[k] = 0; queue[tail++] = k; }
  }
  while (head < tail) {
    const k = queue[head++];
    const c = k % a.cols, r = (k - c) / a.cols;
    for (const [dc, dr] of SIDES) {
      const cc = c + dc, rr = r + dr;
      if (cc < 0 || rr < 0 || cc >= a.cols || rr >= a.rows) continue;
      const j = rr * a.cols + cc;
      if (standable(a, j) && depth[j] < 0) { depth[j] = depth[k] + 1; queue[tail++] = j; }
    }
  }
  const side = (k: number) => {
    const p = centre(a, k);
    return p.y >= a.h * (1 - LOW) && Math.abs(p.x - a.w / 2) >= a.w * MIDDLE;
  };
  const any = depth.some((d, k) => d >= 0 && side(k));
  let best = -1;
  for (let k = 0; k < n; k++) {
    if (depth[k] < 0 || (any && !side(k))) continue;
    if (best < 0 || depth[k] > depth[best]) { best = k; continue; }
    if (depth[k] < depth[best]) continue;
    const p = centre(a, k), q = centre(a, best);
    if (p.y > q.y || (p.y === q.y && Math.abs(p.x - a.w / 2) < Math.abs(q.x - a.w / 2))) best = k;
  }
  return centre(a, best);
}

/** The point it may stand at nearest `p`: `p` itself when it may stand there. */
export function nearest(a: Area, p: Pt): Pt {
  if (standsAt(a, p)) return p;
  let best = -1, d = Infinity;
  for (let k = 0; k < a.region.length; k++) {
    if (!standable(a, k)) continue;
    const q = centre(a, k), e = (q.x - p.x) ** 2 + (q.y - p.y) ** 2;
    if (e < d) { d = e; best = k; }
  }
  return centre(a, best);
}

/** Whether a straight walk from `p` to `q` crosses only cells it may walk: every cell the segment enters, found
 *  by stepping from cell boundary to cell boundary along it, and at a corner crossed exactly, both cells beside
 *  the corner too. */
export function clearLine(a: Area, p: Pt, q: Pt): boolean {
  if (!walksAt(a, p) || !walksAt(a, q)) return false;
  const ok = (c: number, r: number) => c >= 0 && r >= 0 && c < a.cols && r < a.rows && a.region[r * a.cols + c] === a.home;
  let c = Math.floor(p.x / a.cell), r = Math.floor(p.y / a.cell);
  const ce = Math.floor(q.x / a.cell), re = Math.floor(q.y / a.cell);
  const dx = q.x - p.x, dy = q.y - p.y;
  const sx = dx > 0 ? 1 : -1, sy = dy > 0 ? 1 : -1;
  // the share of the segment to its next vertical and horizontal cell boundary, and the share per cell
  const stepX = dx !== 0 ? a.cell / Math.abs(dx) : Infinity, stepY = dy !== 0 ? a.cell / Math.abs(dy) : Infinity;
  let tx = dx !== 0 ? ((sx > 0 ? (c + 1) * a.cell - p.x : p.x - c * a.cell) / Math.abs(dx)) : Infinity;
  let ty = dy !== 0 ? ((sy > 0 ? (r + 1) * a.cell - p.y : p.y - r * a.cell) / Math.abs(dy)) : Infinity;
  for (let n = 0; n < (a.cols + a.rows) * 2 && (c !== ce || r !== re); n++) {
    if (Math.abs(tx - ty) < 1e-9) {
      if (tx > 1) break;
      // through a corner: the two cells beside it are touched as well as the one across it
      if (!ok(c + sx, r) || !ok(c, r + sy)) return false;
      c += sx; r += sy; tx += stepX; ty += stepY;
    } else if (tx < ty) {
      if (tx > 1) break;
      c += sx; tx += stepX;
    } else {
      if (ty > 1) break;
      r += sy; ty += stepY;
    }
    if (!ok(c, r)) return false;
  }
  return true;
}

/** A walk from `from` toward `to`, as the points it turns at, first `from` and last where it stops: `to` when it
 *  may stand there, else the point it may stand at nearest `to`; around whatever lies between, along cells it
 *  may walk. */
export function route(a: Area, from: Pt, to: Pt): Pt[] {
  const start = walksAt(a, from) ? from : nearest(a, from);
  const goal = nearest(a, to);
  const head: Pt[] = start === from ? [from] : [from, start];
  if (clearLine(a, start, goal)) return [...head, goal];
  // the fewest cells by sides, then the turns pulled tight
  const s = cellOf(a, start), g = cellOf(a, goal);
  const prev = new Int32Array(a.region.length).fill(-1);
  const queue = new Int32Array(a.region.length);
  let qh = 0, qt = 0;
  prev[s] = s; queue[qt++] = s;
  while (qh < qt && prev[g] < 0) {
    const k = queue[qh++];
    const c = k % a.cols, r = (k - c) / a.cols;
    for (const [dc, dr] of SIDES) {
      const cc = c + dc, rr = r + dr;
      if (cc < 0 || rr < 0 || cc >= a.cols || rr >= a.rows) continue;
      const j = rr * a.cols + cc;
      if (a.region[j] === a.home && prev[j] < 0) { prev[j] = k; queue[qt++] = j; }
    }
  }
  if (prev[g] < 0) return head;
  const cells: Pt[] = [];
  for (let k = g; k !== s; k = prev[k]) cells.push(centre(a, k));
  cells.push(start);
  cells.reverse();
  cells[cells.length - 1] = goal;
  const out = head;
  let i = 0;
  while (i < cells.length - 1) {
    let j = cells.length - 1;
    while (j > i + 1 && !clearLine(a, cells[i], cells[j])) j--;
    out.push(cells[j]);
    i = j;
  }
  return out;
}

/** How far it may step along the felt from `p` toward `dir` (a lunge, a step back) and come back. */
export function room(a: Area, p: Pt, dir: 1 | -1): number {
  let d = 0;
  while (d < a.w && walksAt(a, { x: p.x + dir * (d + 1), y: p.y })) d += 1;
  return d;
}
