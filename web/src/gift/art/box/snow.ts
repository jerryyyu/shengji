// The snow on the lid: as the lid jumps each heap cracks into chunks that are
// thrown, turn and fall out of sight behind the box, with a little powder.
import { add, drawnAt, eased } from "../space";
import type { Outline, V3 } from "../space";
import { POP, onLid } from "./lid";
import type { Shape } from "./shapes";

/** `p`: its outline in the picture of its `heap`. Thrown so many units a ms, turning so many degrees a ms, `late` ms after the lid. */
interface Chunk { heap: 0 | 1; p: Outline; thrown: V3; turn: number; late: number }
export const CHUNKS: readonly Chunk[] = [
  { heap: 0, p: [60, 114, 86, 114, 89, 124, 85, 131, 91, 139, 88, 146, 93, 151, 84, 150, 78, 153, 60, 150], thrown: [-0.06, -0.02, 0.34], turn: -0.1, late: 0 },
  { heap: 0, p: [86, 114, 124, 114, 124, 152, 93, 151, 88, 146, 91, 139, 85, 131, 89, 124], thrown: [0.02, 0.03, 0.4], turn: 0.07, late: 16 },
  { heap: 0, p: [60, 150, 78, 153, 84, 150, 93, 151, 97, 172, 60, 172], thrown: [-0.03, -0.09, 0.22], turn: -0.05, late: 34 },
  { heap: 1, p: [208, 122, 236, 122, 239, 131, 234, 137, 238, 145, 236, 158, 208, 158], thrown: [0.03, 0.05, 0.37], turn: 0.09, late: 8 },
  { heap: 1, p: [236, 122, 262, 122, 262, 158, 236, 158, 238, 145, 234, 137, 239, 131], thrown: [0.09, 0.02, 0.3], turn: 0.14, late: 26 },
];
const HEAPS = [onLid(-49.7, -42.4), onLid(45.8, 52)] as const;
const FALLS = 0.00125;
/** The drift's top: what falls past it is behind it. */
const GROUND = -118;
/** Grains of powder, and on a phone that cannot keep up; how long each is seen, in ms. */
const [POWDER, LITTLE, SEEN] = [64, 22, 640];

const chunkAt = (since: number) => ({ heap, thrown: [x, y, z], turn, late }: Chunk, of: number): Shape[] => {
  const ms = Math.max(0, since - late);
  const p = add(HEAPS[heap], [x * ms, y * ms, z * ms - FALLS * ms * ms]);
  const [[left, top], [left0, top0]] = [drawnAt(p), drawnAt(HEAPS[heap])];
  return p[2] < GROUND ? [] : [{ is: "chunk", of, x: left - left0, y: top - top0, turn: turn * ms * Math.PI / 180, size: 1 - 0.22 * eased(120, 700, ms) }];
};
/** The same throw every time: the grain's own numbers, each from -0.5 to 0.5. */
const dice = (n: number) => (k: number) => ((n * 7919 + k * 104_729) % 97) / 97 - 0.5;
function grainAt(n: number, since: number): Shape[] {
  const own = dice(n);
  const ms = since - (own(0) + 0.5) * 150;
  if (ms < 0 || ms > SEEN) return [];
  const [x, y] = drawnAt(add(HEAPS[n % 3 === 2 ? 1 : 0], [own(1) * 26 + own(2) * 0.34 * ms, own(3) * 20 + own(4) * 0.22 * ms, 4 + (0.26 + own(5) * 0.3) * ms - FALLS * 0.8 * ms * ms]));
  return [{ is: "dot", x, y, r: (0.8 + (own(6) + 0.5) * 1.5) * (1 - ms / SEEN) }];
}

export function snowShapes(ms: number, little: boolean): Shape[] {
  const since = ms - POP;
  return since < 0 ? [] : [...CHUNKS.flatMap(chunkAt(since)), ...Array.from({ length: little ? LITTLE : POWDER }, (_, n) => grainAt(n, since)).flat()];
}
