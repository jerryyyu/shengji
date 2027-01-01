// The shadow a companion stands in, at the table, on the Collection's stage
// and on the home felt. It is a box of its own on the felt, beside the boxes
// that turn and lift the figure, so a jump or a step leaves it there: it shrinks and softens as the body rises (`shadeFrames` in
// beats.ts plays on `box`). The figure over it is drawn without one.
import { useId, useMemo } from "react";
import type { RefObject } from "react";
import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";
import { groundShadow, shadowDefs } from "./rig";
import { shadeAside } from "./shadeAside";
import type { Pose } from "./Companion";
import { parseArt, renderArt } from "./Tractor";
import "./shade.css";

/** `dir` is the way the figure faces: a drawing's shadow is a little off its middle, so it goes to the other side as
 *  the figure turns. `hidden` while the drawing has its own (a special, whose keyframes move it).
 *  `pose` is a hop or a cheer the drawing itself jumps in: the shadow plays that pose's own keyframes under it, from the start
 *  at each new `run`. */
export function Shade({ kind, size, dir, hidden, side, box, pose, run = 0 }: {
  kind: DrawnKind; size: number; dir: 1 | -1; hidden: boolean;
  side: RefObject<HTMLSpanElement | null>; box: RefObject<HTMLSpanElement | null>;
  pose?: Pose | undefined; run?: number;
}) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  const art = useMemo(() => renderArt(parseArt(`<defs>${shadowDefs(id)}</defs>${groundShadow(id, 200, DRAWINGS[kind].stand[1])}`)), [id, kind]);
  return (
    <span className="tc-shade" ref={side} style={{ transform: shadeAside(kind, dir), visibility: hidden ? "hidden" : undefined }}>
      <span className="tc-shade-box" ref={box}>
        <svg key={run} className={pose ? `${DRAWINGS[kind].char ? "cmp-char " : ""}cmp-${pose}` : undefined} width={size} height={size} viewBox="0 0 400 400" aria-hidden="true" focusable="false">{art}</svg>
      </span>
    </span>
  );
}
