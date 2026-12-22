// A board's pictures: its still art and its widgets, edge to edge under
// everything else on the felt. It takes no taps itself; whoever draws it
// (the table, the Collection's stage) hears them and tells the runners.
import { useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, Ref } from "react";
import { WINDOWS, WINDOW_IDS, ZONE, edgeOf, spotOf } from "./slots";
import { propParts, propsOf } from "./props";
import type { Prop } from "./props";
import { WidgetRunner, movesOf, settleAll } from "./runner";
import type { RunnerDeps } from "./runner";
import { TapMark } from "./art/TapMark";
import type { VarStyle } from "./tokens";
import type { BoardArt as Art, Box, Cue, Fixture, FixtureId, Part, Place, Spark, Spot, Still, TapId, Widget } from "./types";
import "./boards.css";

type Point = readonly [number, number];
const NOWHERE: Place = { felt: [0, 0, 0, 0], centre: [0, 0] };
/** What a prop or a fixture is run with: it moves only where it stands, and sets off nothing. */
const alone = (part: RunnerDeps["part"]): RunnerDeps => ({ part, place: () => NOWHERE, middleOf: () => ORIGIN, spark: () => {} });
const ORIGIN: Point = [0, 0];
const CORNERS = ["tl", "tr", "bl", "br"] as const;

const at = ([x, y, w, h]: Box, [ox, oy] = ORIGIN): CSSProperties => ({ left: x - ox, top: y - oy, width: w, height: h });

function Picture({ src, style, className }: { src: string; style?: CSSProperties; className?: string }) {
  return <img className={className} src={src} style={style} alt="" draggable={false} />;
}

/** The still art anchored at `place`, moved by `by`. */
function Stills({ art, place, by = ORIGIN }: { art: Art; place: Still["at"]; by?: Point }) {
  return art.still.filter((s) => s.at === place && !s.poke).map((s) => (
    <Picture key={s.src} src={s.src} style={{ ...at(s.box, [-by[0], -by[1]]), ...(s.opacity === undefined ? {} : { opacity: s.opacity }) }} />));
}

type Keep = (id: string, el: HTMLElement | null) => void;

function Parts({ parts, from = ORIGIN, keep }: { parts: readonly Part[]; from?: Point; keep: Keep }) {
  return parts.map(({ id, box, origin, src, parts: inner }) => {
    const [x, y, w, h] = box;
    const [ox, oy] = origin ?? [x + w / 2, y + h / 2];
    return (
      <span key={id} className="board-part" ref={(el) => keep(id, el)}
            style={{ ...at(box, from), transformOrigin: `${ox - x}px ${oy - y}px` }}>
        {src ? <Picture src={src} /> : null}
        {inner ? <Parts parts={inner} from={[x, y]} keep={keep} /> : null}
      </span>
    );
  });
}

const idsOf = (parts: readonly Part[]): string[] => parts.flatMap((p) => [p.id, ...idsOf(p.parts ?? [])]);

function PropArt({ prop, keep }: { prop: Prop; keep: Keep }) {
  const [wx, wy] = WINDOWS[prop.at];
  const [x, y] = prop.box;
  return (
    <div className="board-press" data-window={prop.at} style={at(prop.box, [-wx, -wy])} ref={(el) => keep("press", el)}>
      <Parts parts={propParts(prop)} from={[x, y]} keep={keep} />
    </div>
  );
}

/** Where a widget's box stands, `u` px to a board unit. */
function spotStyle(spot: Spot, u: number): CSSProperties {
  const [w, h] = spot.draw;
  const { edge, at: from } = edgeOf(spot, w, u);
  return {
    [edge]: from, top: (spot.y - h / 2) * u, width: w, height: h, transformOrigin: `${edge} top`, transform: scaled(u),
  };
}
const scaled = (u: number) => (u === 1 ? undefined : `scale(${u})`);

function Slot({ widget, u, hidden, spark, keep }: { widget: Widget; u: number; hidden: boolean; spark: boolean; keep: Keep }) {
  const { slot, still, parts } = widget;
  const spot = spotOf(widget);
  return (
    <div className="board-slot" data-slot={slot} data-solid={spot.solid && !hidden ? "" : undefined}
         style={{ ...spotStyle(spot, u), visibility: hidden ? "hidden" : undefined }} ref={(el) => keep("slot", el)}>
      <div className="board-press" data-hangs={slot === "E" ? "" : undefined} ref={(el) => keep("press", el)}>
        {still ? <Picture src={still} style={at([0, 0, ...spot.draw])} /> : null}
        <Parts parts={parts.filter((p) => p.at !== "centre")} keep={keep} />
      </div>
      {spark ? <TapMark at={spot.spark} /> : null}
    </div>
  );
}

export interface BoardHandle {
  /** The widget or prop at `spot` was tapped: whether it answered. */
  tap(spot: TapId): boolean;
  /** A finger is down on the one at `spot`, or on none: it lifts while a tap would be taken. */
  press(spot: TapId | null): boolean;
  cue(name: Cue): void;
  /** The table has moved on: no tap made before is still to play. */
  forget(): void;
}

/** The art of a board at `u` px to a unit; `hidden` slots are not drawn, and
 *  those in `sparks` show their spark, faint while `resting` (they take no tap now).
 *  `boxOf` measures an element in the felt's own px, for the acts that cross the felt. */
export function BoardArt({ art, u, boxOf, hidden = "", sparks = "", resting = false, handle }: {
  art: Art; u: number; boxOf: (el: Element | null) => Box; hidden?: string; sparks?: string; resting?: boolean; handle: Ref<BoardHandle>;
}) {
  const root = useRef<HTMLDivElement>(null);
  const centre = useRef<HTMLDivElement>(null);
  const [els] = useState(() => new Map<string, HTMLElement>());
  const runners = useRef(new Map<TapId | FixtureId, WidgetRunner>());
  const measure = useRef({ boxOf, u });
  measure.current = { boxOf, u };
  const keep = (slot: TapId | FixtureId): Keep => (id, el) => {
    if (el) els.set(`${slot}/${id}`, el);
    else els.delete(`${slot}/${id}`);
  };

  // a layout effect: its cleanup runs while the parts are still there to pose
  useLayoutEffect(() => {
    const own = runners.current;
    for (const w of art.widgets) {
      const part = (id: string) => els.get(`${w.slot}/${id}`) ?? null;
      const place = (): Place => {
        const { boxOf: box, u: k } = measure.current;
        const [sx, sy] = box(part("slot"));
        const [fx, fy, fw, fh] = box(root.current);
        const [cx, cy] = box(centre.current);
        return { felt: [(fx - sx) / k, (fy - sy) / k, fw / k, fh / k], centre: [(cx - sx) / k, (cy - sy) / k] };
      };
      const middleOf = (to: Spark["to"]): Point => {
        const { boxOf: box, u: k } = measure.current;
        const [sx, sy] = box(part("slot"));
        const [x, y, width, height] = box(els.get(`${to}/${art.fixtures?.find((f) => f.id === to)?.parts[0].id ?? "slot"}`) ?? null);
        return [(x + width / 2 - sx) / k, (y + height / 2 - sy) / k];
      };
      own.set(w.slot, new WidgetRunner(w, idsOf(w.parts), { part, place, middleOf, spark: (to) => own.get(to)?.cue("sparked") }));
    }
    for (const f of art.fixtures ?? []) {
      own.set(f.id, new WidgetRunner({ ...f, cooldown: 0 }, idsOf(f.parts), alone((id) => els.get(`${f.id}/${id}`) ?? null)));
    }
    for (const prop of propsOf(art)) {
      own.set(prop.at, new WidgetRunner(movesOf(prop.poke), idsOf(propParts(prop)), alone((id) => els.get(`${prop.at}/${id}`) ?? null)));
    }
    // a page no longer shown holds nothing mid-act
    const seen = () => { if (document.visibilityState === "hidden") settleAll(own); };
    document.addEventListener("visibilitychange", seen);
    return () => {
      document.removeEventListener("visibilitychange", seen);
      settleAll(own);
      own.clear();
    };
  }, [art, els]);

  useImperativeHandle(handle, () => ({
    tap: (spot) => runners.current.get(spot)?.tap() ?? false,
    press: (spot) => {
      const lifts = spot !== null && runners.current.get(spot)?.ready === true;
      for (const id of runners.current.keys()) els.get(`${id}/press`)?.toggleAttribute("data-pressed", lifts && id === spot);
      return lifts;
    },
    cue: (name) => { if (document.visibilityState !== "hidden") for (const r of runners.current.values()) r.cue(name); },
    forget: () => { for (const r of runners.current.values()) r.forget(); },
  }), [els]);

  const transform = scaled(u);
  const fixtures = (at: Fixture["at"]) => (art.fixtures ?? []).filter((f) => f.at === at).map((f) => <div key={f.id} data-fixture={f.id}><Parts parts={f.parts} keep={keep(f.id)} /></div>);
  const zone: VarStyle = { marginTop: -ZONE.up * u, height: (ZONE.up + ZONE.down) * u, "--board-zone": `${ZONE.w * u}px` };
  return (
    <div className="board" ref={root} data-resting={resting ? "" : undefined} aria-hidden="true">
      <div className="board-zone" style={zone}>
        {art.still.filter((s) => s.at === "zone").map((s) => <Picture key={s.src} className="board-field" src={s.src} />)}
        {CORNERS.map((c) => <div key={c} className={`board-corner ${c}`} style={{ transform }}><Stills art={art} place={c} />{fixtures(c)}</div>)}
      </div>
      <div className="board-centre" style={{ transform }}>
        <Stills art={art} place="centre" />
        {fixtures("centre")}
        {WINDOW_IDS.map((w) => <Stills key={w} art={art} place={w} by={WINDOWS[w]} />)}
        {propsOf(art).map((prop) => <PropArt key={prop.at} prop={prop} keep={keep(prop.at)} />)}
      </div>
      <div className="board-centre" style={{ transform }} ref={centre}>
        {art.widgets.map((w) => <Parts key={w.slot} parts={w.parts.filter((p) => p.at === "centre")} keep={keep(w.slot)} />)}
      </div>
      {art.widgets.map((w) => <Slot key={w.slot} widget={w} u={u} hidden={hidden.includes(w.slot)} spark={sparks.includes(w.slot)} keep={keep(w.slot)} />)}
    </div>
  );
}
