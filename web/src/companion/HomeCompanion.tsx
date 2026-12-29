// Your own companion on the home felt, standing by your hand the way your
// seat's figure stands at the table: the table's figure and colourway at
// about its seat's size, the Collection stage's walks and at-rest moments,
// kept calm (a stroll and its habit, a store character's trail and cue; no
// burst or shower comes by itself). A tap on it hops it, or plays a store
// character's special; a tap anywhere on the felt walks it there, around
// the hands, or to the nearest place nothing lies, and it walks back to its
// spot beside your hand after a moment. It is drawn beneath the felt's cards
// and win tag, which pass over it as it walks; it never covers a hand and
// never stops where a played card or the tag lies (`homeArea`), measured off
// the felt once and again as it is resized, never per frame; where the felt
// has no ground that fits it, it is not drawn. Nothing moves while the felt
// is out of view or the page is hidden, and under Reduce Motion it stands
// still. Shown as the table shows companions: with the Collection on and
// companions not switched off.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "../auth";
import { Companion } from "./Companion";
import { Shade } from "./Shade";
import { useCompanions } from "./feature";
import { sessionTier } from "./flairLayer";
import { bothSides, freeArea, nearest, room, route } from "./homeArea";
import type { Area, Ground, Pt } from "./homeArea";
import { parseLook } from "./look";
import { useLivePose } from "./livePose";
import type { CycleStep } from "./livePose";
import { shownAtTable, useCompanionMode } from "./mode";
import { ownLook } from "./own";
import { useStageFlair } from "./stageFlair";
import type { Roam, StageMoment } from "./stageFlair";
import "./collection.css";

export type { Box, Ground } from "./homeArea";

/** At rest it only stands; its moments are the stage's calm ones. */
const HOME_CYCLE: readonly CycleStep[] = [["idle", 60000]];
export const HOME_MOMENTS: readonly StageMoment[] = ["stroll", "habit"];
/** Its size: the table's bottom seat's share of a phone's width, scaled to the felt, kept within the seat's
 *  phone base and tablet largest; on a felt with no ground on both its sides for that, smaller, down to `SMALLEST`
 *  of it (a small phone's felt is about 120px tall). */
const SHARE = 0.12, LEAST_PX = 40, MOST_PX = 76, SMALLEST = 0.7;

/** How far its feet sit above the felt's foot, unmoved. */
export const footOf = (h: number) => Math.max(4, Math.round(h * 0.03));

/** The figure's ground on a felt `w` by `h` keeping `away`: the area at its natural size, else the largest a
 *  smaller with ground on both sides, so a tap on either walks it there; else the largest that has any; null when
 *  none has. */
export function placeFigure(w: number, h: number, away: Ground): Area | null {
  const natural = Math.round(Math.min(MOST_PX, Math.max(LEAST_PX, w * SHARE)));
  let any: Area | null = null;
  for (let size = natural; size >= Math.round(natural * SMALLEST); size -= 2) {
    const a = freeArea(w, h, away, size);
    if (a && bothSides(a)) return a;
    any ??= a;
  }
  return any;
}

/** Its strolls by itself: a short way about its spot, a figure across and a little up or down, by turns. */
const STROLLS: readonly Pt[] = [{ x: 1.1, y: 0 }, { x: -1.1, y: -0.35 }, { x: -1.1, y: 0 }, { x: 1.1, y: -0.35 }];

/** The stage's roam over `a`, in px from where the figure stands untranslated (its feet at the felt's middle
 *  across, `footOf` above its foot). */
export function roamOf(a: Area): Roam {
  const origin = { x: a.w / 2, y: a.h - footOf(a.h) };
  const felt = (p: Pt): Pt => ({ x: p.x + origin.x, y: p.y + origin.y });
  const mine = (p: Pt): Pt => ({ x: p.x - origin.x, y: p.y - origin.y });
  return {
    origin,
    rest: mine(a.rest),
    route: (from, to) => route(a, felt(from), felt(to)).map(mine),
    near: (p) => mine(nearest(a, felt(p))),
    room: (p, dir) => room(a, felt(p), dir),
    stroll: (k) => {
      const s = STROLLS[k % STROLLS.length];
      return mine(nearest(a, { x: a.rest.x + s.x * a.size, y: a.rest.y + s.y * a.size }));
    },
  };
}

/** The figure on its felt: `away` measures what it keeps off (the hands) and where it may not stand (where
 *  played cards lie, the win tag). */
function Figure({ look, away }: { look: string; away: (felt: HTMLElement) => Ground }) {
  const { kind, colour } = parseLook(look);
  const felt = useRef<HTMLDivElement>(null);
  const walk = useRef<HTMLSpanElement>(null);
  const face = useRef<HTMLSpanElement>(null);
  const move = useRef<HTMLSpanElement>(null);
  const shade = useRef<HTMLSpanElement>(null);
  const shadeSide = useRef<HTMLSpanElement>(null);
  const back = useRef<HTMLCanvasElement>(null);
  const front = useRef<HTMLCanvasElement>(null);
  const [area, setArea] = useState<Area | null>(null);
  const measure = useRef(away);
  measure.current = away;
  useLayoutEffect(() => {
    const el = felt.current;
    if (!el) return;
    let w = -1, h = -1;
    const read = () => {
      if (el.clientWidth === w && el.clientHeight === h) return;
      w = el.clientWidth; h = el.clientHeight;
      setArea(w > 0 && h > 0 ? placeFigure(w, h, measure.current(el)) : null);
    };
    read();
    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(read);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, []);
  const roam = useMemo(() => (area ? roamOf(area) : undefined), [area]);
  const live = useLivePose(kind, HOME_CYCLE, felt);
  const size = area?.size ?? 0;
  const flair = useStageFlair(kind, colour, size, live.pose, live.key, live.paused,
    { felt, walk, face, move, shade, shadeSide, back, front }, 0, () => {},
    { moments: HOME_MOMENTS, roam, sampler: sessionTier });
  // a store character's tap is its special, as on the stage; any other hops
  const tapped = () => {
    flair.yield();
    if (flair.material) live.tap();
    else live.play("hop");
  };
  return (
    <div ref={felt} className={`home-cmp${live.paused ? " live-paused" : ""}`} onClick={area ? flair.onFelt : undefined}
         data-rest={roam ? `${Math.round(roam.rest.x)},${Math.round(roam.rest.y)}` : undefined}>
      {flair.material ? <canvas className="char-flair" data-depth="back" ref={back} aria-hidden="true" /> : null}
      {area ? (
        <div className="home-cmp-row" style={{ height: size, bottom: footOf(area.h) }}>
          <span className="char-walk" ref={walk}>
            <Shade kind={kind} size={size} dir={flair.dir} hidden={live.pose === "react"} side={shadeSide} box={shade} pose={live.pose} run={live.key} />
            <span className="char-face" ref={face}>
              <span className="coll-figure" onClick={tapped}>
                <span className="char-box" ref={move}>
                  <Companion key={live.key} kind={kind} colour={colour} size={size} state={live.pose} idle="rest" grounded blink={flair.blink}
                             onPoseEnd={live.onPoseEnd} />
                </span>
              </span>
            </span>
          </span>
        </div>
      ) : null}
      {flair.material ? <canvas className="char-flair" data-depth="front" ref={front} aria-hidden="true" /> : null}
    </div>
  );
}

/** The viewer's own companion on the home felt, or nothing where the table would draw none. */
export default function HomeCompanion({ away }: { away: (felt: HTMLElement) => Ground }) {
  const shown = useCompanions();
  const account = useAuth();
  const user = account.status === "in" ? account.user ?? null : null;
  const mode = useCompanionMode(user);
  if (!shown || !shownAtTable(mode)) return null;
  return <Figure look={ownLook(user)} away={away} />;
}
