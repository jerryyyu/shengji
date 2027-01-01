// The gift's box as a solid once its lid has jumped: the lid in flight, the
// snow thrown off it, and the inside. The box's outside stays a picture. What
// it looks like at a moment is worked out from that moment alone.
import { eased } from "../space";
import type { Outline } from "../space";
import { insideShapes, nearestTissue, rimLight } from "./inside";
import { LID_END, POP, glowAt, lidPose, lidShapes } from "./lid";
import type { Shape } from "./shapes";
import { snowShapes } from "./snow";

export interface BoxFrame {
  /** Behind the rising board, and what tells one picture of it from the next. */
  back: () => Shape[];
  key: string;
  /** Before the board. */
  front: readonly Shape[];
  lid: { shapes: readonly Shape[]; middle: Outline } | null;
}
/** The front leaf is seen once the lid is this high. */
const CLEAR = 26;

/** The box `ms` into the opening; with less powder when `little`. */
export function boxAt(ms: number, little = false): BoxFrame {
  const [glow, parted] = [glowAt(ms), eased(1180, 1650, ms)];
  const pose = ms >= POP ? lidPose(ms) : null;
  return {
    back: () => insideShapes(glow, parted), key: `${Math.round(glow * 18)}|${Math.round(parted * 24)}`,
    lid: pose && ms < LID_END ? lidShapes(pose, glow) : null,
    front: [...(pose && pose.by[2] > CLEAR ? nearestTissue(glow, parted) : []), ...snowShapes(ms, little), ...(glow > 0 ? [rimLight(glow)] : [])],
  };
}
