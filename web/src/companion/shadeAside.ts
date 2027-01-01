import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";

/** Where the ground shadow of a figure facing `dir` stands beside the middle of its box, as a transform. */
export const shadeAside = (kind: DrawnKind, dir: 1 | -1): string => `translateX(${((DRAWINGS[kind].stand[0] - 200) / 4) * dir}%)`;
