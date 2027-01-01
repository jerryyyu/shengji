// A companion as a figure, and as the round portrait that stands for a
// person wherever a name is shown. The figure's poses are CSS animations of
// transform and opacity only (companion.css, and companion.store.css for the
// drawn characters and the Tractor's rider); under Reduce Motion each pose
// is drawn still, at its peak.
import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { prefersReducedMotion } from "../motion";
import { parseArt, renderArt } from "./Tractor";
import { DRAWINGS } from "./kinds";
import type { DrawnColour, DrawnKind } from "./kinds";
import { companionSize } from "./rig";
import type { CharPose } from "./rig";
import { lookId, parseLook } from "./look";
import "./companion.css";
import "./companion.store.css";

export type Pose = CharPose;

/** The poses that play once and end. */
const ONCE: ReadonlySet<Pose> = new Set(["hop", "cheer", "react"]);
/** The pose drawings a figure keeps: at the table it goes between rest, a hop, a cheer and a trick lost all round, and a
 *  drawing made again as a jump starts is work in the jump's first frame. */
const KEPT_POSES = 4;
/** How long a still pose stands before it ends, under Reduce Motion. */
const STILL_MS = 1000;

/** The suit the Lucky Cat's card turns up on one play: a joker about one
 *  play in twelve, else one of the four suits. */
export const pickSuit = (r: number): string => (r < 1 / 12 ? "j" : "shcd"[Math.min(3, Math.floor(((r - 1 / 12) / (11 / 12)) * 4))]);

/** How far a drawing may reach past its square in any pose, in shares of its size: a head thrown up, a
 *  card fanned over it, a horn or a paw out to the side. The svg draws it there (overflow visible), but
 *  WebKit paints a composited box (a figure's move box, as it scales) only as far as its descendants'
 *  boxes reach, so the svg's overflow is cut flat at its edge. `Room` puts boxes there for it. */
export const ROOM = { top: 0.25, side: 0.15, bottom: 0.05 } as const;

/** The room round a `size`-pixel figure: a box that reaches `ROOM` past it, its margins taking the same back,
 *  so the figure lays out, measures and scales about its feet as it would without it. */
export function Room({ size, children }: { size: number; children: ReactNode }) {
  const [t, x, b] = [ROOM.top, ROOM.side, ROOM.bottom].map((k) => Math.ceil(k * size));
  return <span className="cmp-room" style={{ padding: `${t}px ${x}px ${b}px`, margin: `-${t}px -${x}px -${b}px` }}>{children}</span>;
}

/** The whole companion in a `size`-pixel square. `hop`, `cheer` and `react`
 *  play once and then call `onPoseEnd`, so the owner returns it to `idle`.
 *  It is one figure wherever it is drawn: nothing of it is a team's. At
 *  the table `level` (the team's level index, 2 is 0) grows it from `size` toward
 *  `max`; a level gained pops it from its old size, unless `grow` is false
 *  (the table plays its own level-up move). `still` draws the pose at
 *  its peak with nothing moving; it is on by itself under Reduce Motion.
 *  `idle` says how idle and sleep move: `loop` (their own endless loops) or
 *  `rest` (still, so a page at rest draws no frames). `blink` shuts the
 *  eyes of a still drawing for a moment. `table` draws it for a figure whose jump and shadow are its table's own
 *  (`TableCompanions.tsx`): in a hop or a cheer only its parts move, and it has no shadow but in its special.
 *  `grounded` leaves the shadow to its felt (`Shade`) the same way, the drawing making its own jumps.
 *  `sad` shuts its eyes and drops its head, for a trick lost. */
export function Companion({ kind = "tractor", colour, size, state = "idle", level, max, still, idle = "loop", grow = true, blink = false, table = false, grounded = table, sad = false, onPoseEnd }: {
  kind?: DrawnKind; colour: DrawnColour; size: number; state?: Pose; level?: number; max?: number;
  still?: boolean | undefined; idle?: "loop" | "rest"; grow?: boolean; blink?: boolean; table?: boolean; grounded?: boolean; sad?: boolean; onPoseEnd?: () => void;
}) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  const drawing = DRAWINGS[kind];
  const px = level === undefined ? size : companionSize(size, level, max ?? Number.POSITIVE_INFINITY);
  const calm = still ?? prefersReducedMotion();
  // Keep the drawings local to this figure's SVG ids. A new look starts fresh.
  const draw = useMemo(() => {
    const recent: { pose: Pose; reduced: boolean; nodes: ReactNode[] }[] = [];
    return (pose: Pose, reduced: boolean) => {
      const hit = recent.find((entry) => entry.pose === pose && entry.reduced === reduced);
      if (hit) return hit.nodes;
      const nodes = renderArt(parseArt(drawing.markup(colour, id, { pose, detail: true, still: reduced, shadow: !grounded || pose === "react" })));
      if (recent.length === KEPT_POSES) recent.shift();
      recent.push({ pose, reduced, nodes });
      return nodes;
    };
  }, [drawing, colour, id, grounded]);
  // at the table a hop is the figure at rest with its parts moving, so nothing is drawn again as it starts or ends
  const hopping = table && state === "hop";
  const art = draw(sad ? "sleep" : hopping ? "idle" : state, calm || hopping);

  // each play of the Lucky Cat's reaction turns up a card of its own
  const suit = useMemo(() => (kind === "cat" && state === "react" ? pickSuit(Math.random()) : undefined), [kind, state]);

  // a level gained grows the figure from the size it stood at
  const was = useRef(px);
  const [from, setFrom] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (grow && px > was.current && !prefersReducedMotion()) setFrom(was.current / px);
    was.current = px;
  }, [px, grow]);

  // a still pose plays no animation, so it ends on a timer
  useEffect(() => {
    if (!ONCE.has(state) || !calm) return;
    const timer = window.setTimeout(() => onPoseEnd?.(), STILL_MS);
    return () => window.clearTimeout(timer);
  }, [state, calm, onPoseEnd]);

  const resting = !ONCE.has(state);
  const poseCls = calm && ONCE.has(state) ? "" : resting && idle === "rest" ? `cmp-${state} cmp-rest` : `cmp-${state}`;
  const cls = ["cmp", drawing.char ? "cmp-char" : "", `cmp-${kind}`, poseCls, calm ? "cmp-still" : "",
    from !== null ? "cmp-grow" : "", blink ? "cmp-blink" : "", table ? "cmp-tbl" : ""].filter(Boolean).join(" ");
  const [zx, zy] = drawing.z;
  return (
    <svg className={cls} data-pose={sad ? "sad" : state} width={px} height={px} viewBox="0 0 400 400" aria-hidden="true" focusable="false" data-suit={suit}
         style={from !== null ? { "--cmp-from": from.toFixed(3) } as CSSProperties : undefined}
         onAnimationEnd={(e) => {
           if (e.target === e.currentTarget && e.animationName === "cmp-grow") setFrom(null);
           else if (ONCE.has(state) && (e.target as Element).classList.contains("cmp-body")) onPoseEnd?.();
         }}>
      {art}
      {state === "sleep" ? <text className="cmp-z" x={zx} y={zy} fontSize="54" fontWeight="700" fill="#e8ede8">z</text> : null}
    </svg>
  );
}

/** The walker moves independently of its drawing. Keep the same figure
 *  while a deal, card play or walking cue only updates its surroundings. */
export const TableFigure = memo(function TableFigure({ size, kind, colour, blink, drawn }: {
  size: number; kind: DrawnKind; colour: DrawnColour; blink: boolean; drawn: Pose | "sad";
}) {
  return <Room size={size}>
    <Companion kind={kind} colour={colour} size={size} grow={false}
               blink={blink} still={drawn === "idle" || drawn === "sleep" || drawn === "sad" ? true : undefined} idle="rest"
               table sad={drawn === "sad"} state={drawn === "sad" ? "idle" : drawn} />
  </Room>;
});

/** A person's portrait: their look's companion on its ground, in a disc of
 *  `size` pixels. A bot has none; it keeps its initial (`initial`). */
export function Portrait({ look, size, bot = false, initial = "" }: {
  look: string | null | undefined; size: number; bot?: boolean; initial?: string;
}) {
  if (bot) {
    return (
      <span className="avatar portrait-bot" aria-hidden="true"
            style={{ width: size, height: size, fontSize: Math.round(size * 0.46) }}>
        {initial.slice(0, 1).toUpperCase() || "·"}
      </span>
    );
  }
  const shown = parseLook(look);
  return <img className="portrait" data-look={lookId(shown)} src={DRAWINGS[shown.kind].portraitUrl(shown.colour, size < 40)}
              width={size} height={size} alt="" aria-hidden="true" draggable={false} />;
}
