// A way over the box that ribbon lies on, and as much of it as is still there.
import { add, cross, lerp, mul, norm, sub, within } from "../space";
import type { V3 } from "../space";

/** A point, and the way the face it is on looks. */
type Way = readonly [at: V3, face: V3];
/** Points evenly along, how far along each is, and how long it all is. */
interface Laid { at: V3[]; face: V3[]; along: number[]; long: number }
/** Laid twice as finely in `fine`. */
export interface Path extends Laid { fine: Laid }

const between = (a: Way, b: Way, t: number): Way => [lerp(a[0], b[0], t), lerp(a[1], b[1], t)];
/** The corners cut, twice over. */
function rounded(way: readonly Way[], times = 2): readonly Way[] {
  if (times === 0) return way;
  const cut = way.slice(1).flatMap((to, n) => [between(way[n], to, 0.25), between(way[n], to, 0.75)]);
  return rounded([way[0], ...cut, way[way.length - 1]], times - 1);
}
function stepped(way: readonly Way[], step: number): Laid {
  const out: Laid = { at: [way[0][0]], face: [norm(way[0][1])], along: [0], long: 0 };
  let next = 0;
  for (let n = 1; n < way.length; n++) {
    const [a, b] = [way[n - 1], way[n]];
    const far = Math.hypot(...sub(b[0], a[0]));
    if (far >= 1e-6) {
      while (next + step <= out.long + far) {
        next += step;
        const [at, face] = between(a, b, (next - out.long) / far);
        out.at.push(at);
        out.face.push(norm(face));
        out.along.push(next);
      }
      out.long += far;
    }
  }
  return out;
}
export function lay(way: readonly Way[], step = 4): Path {
  const round = rounded(way);
  return { ...stepped(round, step), fine: stepped(round, step / 2) };
}

/** How far before its end a free end lifts off the box. */
const LIFTS = 22;
/** The first `keep` of `path`, the end of it lifting off and turning by `peel`. */
export function laid({ at, face, along }: Laid, keep: number, peel: number): { at: V3[]; across: V3[]; along: number[] } {
  const last = at.length - 1;
  const out: { at: V3[]; across: V3[]; along: number[] } = { at: [], across: [], along: [] };
  for (let n = 0; n <= last && along[n] <= keep; n++) {
    const across = norm(cross(face[n], norm(sub(at[Math.min(last, n + 1)], at[Math.max(0, n - 1)]))));
    const k = within((along[n] - (keep - LIFTS)) / LIFTS) * peel;
    const turn = 0.9 * k * k;
    out.at.push(k > 0 ? add(at[n], mul(face[n], 7 * k * k)) : at[n]);
    out.across.push(k > 0 ? norm(add(mul(across, Math.cos(turn)), mul(face[n], Math.sin(turn)))) : across);
    out.along.push(along[n]);
  }
  return out;
}
