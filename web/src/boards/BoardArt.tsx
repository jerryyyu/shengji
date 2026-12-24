// A board's pictures: its still art and its widgets, edge to edge under
// everything else on the felt. It takes no taps itself; whoever draws it
// (the table, the Collection's stage) hears them and tells the runners.
import { memo, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, ReactNode, Ref, SyntheticEvent } from "react";
import { WINDOWS, WINDOW_IDS, ZONE, edgeOf, spotOf } from "./slots";
import type { Fit } from "./slots";
import { useLocale } from "../i18n/locale";
import { nameOf } from "./names";
import { hopping, hopsOf, idsOf } from "./props";
import { WidgetRunner, movesOf, settleAll } from "./runner";
import type { RunnerDeps } from "./runner";
import { TapMark } from "./art/TapMark";
import type { VarStyle } from "./tokens";
import type { BoardArt as Art, Box, Cue, Fixture, FixtureId, Flip, Floor, Hop, Part, Place, SlotId, Spark, Spot, Still, TapId, Widget, WindowId } from "./types";
import "./boards.css";

type Point = readonly [number, number];
const ORIGIN: Point = [0, 0];
const NOWHERE: Place = { felt: [0, 0, 0, 0], centre: ORIGIN, window: () => ORIGIN };
/** What a prop or a fixture is run with: it moves only where it stands, and sets off nothing. */
const alone = (part: RunnerDeps["part"]): RunnerDeps => ({ part, place: () => NOWHERE, middleOf: () => ORIGIN, spark: () => {} });
const NONE: Fits = {};
const ZONE_H = ZONE.up + ZONE.down;
const CORNERS = ["tl", "tr", "bl", "br"] as const;

const at = ([x, y, w, h]: Box, [ox, oy] = ORIGIN): CSSProperties => ({ left: x - ox, top: y - oy, width: w, height: h });

/** A picture that did not arrive leaves the table without it, and no broken frame, until one does arrive in its place. */
const unseen = (e: SyntheticEvent<HTMLImageElement>) => { e.currentTarget.style.visibility = "hidden"; };
const seen = (e: SyntheticEvent<HTMLImageElement>) => { e.currentTarget.style.visibility = ""; };
/** `prop`: a thing standing on the table, which no companion stops on. */
function Picture({ src, style, className, flip, prop = false }: { src: string; style?: CSSProperties; className?: string; flip?: Flip | undefined; prop?: boolean }) {
  return <img className={prop ? "board-prop" : className} src={src} style={flip ? { ...style, transform: `scale(${flip.join(", ")})` } : style} alt="" draggable={false} onError={unseen} onLoad={seen} />;
}

/** The still art anchored at `place`. */
function Stills({ art, place }: { art: Art; place: Still["at"] }) {
  return art.still.filter((s) => s.at === place && !s.hop).map((s) => (
    <Picture key={s.src} src={s.src} flip={s.flip} prop={s.at.startsWith("window-")} style={{ ...at(s.box), ...(s.opacity === undefined ? {} : { opacity: s.opacity }) }} />));
}

/** Words a part paints, in the player's script as it is now: a change of language redraws them alone, so what the
 *  board holds (a lamp lit or not) stays as it was. */
function Words({ words, tall }: { words: NonNullable<Part["words"]>; tall: number }) {
  useLocale();
  const { ink, glow, only } = words;
  const text = nameOf(words.text);
  const drawn = only === undefined ? text : <span>{text.slice(0, only)}<i style={{ color: ink, textShadow: glow }}>{text[only]}</i>{text.slice(only + 1)}</span>;
  return <span className="board-words" style={{ fontSize: tall, ...(only === undefined ? { color: ink, textShadow: glow } : { color: "transparent" }) }}>{drawn}</span>;
}

type Keep = (id: string, el: HTMLElement | null) => void;
type KeepOf = (of: TapId | FixtureId) => Keep;

/** `prop`: the first of them is a thing standing on the table (`Picture`). */
function Parts({ parts, from = ORIGIN, keep, prop = false }: { parts: readonly Part[]; from?: Point; keep: Keep; prop?: boolean }) {
  return parts.map(({ id, box, origin, clip, src, flip, cloth, words, on, beside, parts: inner }, n) => {
    const [x, y, w, h] = box;
    const [ox, oy] = origin ?? [x + w / 2, y + h / 2];
    return (
      <span key={id} className={prop && n === 0 ? "board-part board-prop" : "board-part"} ref={(el) => keep(id, el)} data-on={on} data-beside={beside} data-clip={clip}
            style={{ ...at(box, from), transformOrigin: `${ox - x}px ${oy - y}px` }}>
        {src ? <Picture src={src} flip={flip} /> : null}
        {cloth ? <span className="board-cloth" style={{ backgroundImage: `url(${cloth})` }} /> : null}
        {words ? <Words words={words} tall={h} /> : null}
        {inner ? <Parts parts={inner} from={[x, y]} keep={keep} /> : null}
      </span>
    );
  });
}

/** The parts of others that `w` places in its own states, as `R/warm`. */
const heldBy = (w: Widget): string[] => [...new Set(Object.values(w.states).flatMap(({ pose }) => Object.keys(pose)).filter((id) => id.includes("/")))];

/** What stands about the middle of a window. */
function Window({ id, children }: { id: WindowId; children: ReactNode }) {
  const [left, top] = WINDOWS[id];
  return <div className="board-window" data-at={id} style={{ left, top }}>{children}</div>;
}

/** A thing that hops, drawn in `box`, over its shadow. The spot it stands on and its
 *  shadow stay, so a tap is told by where it rests; `stands`, one no companion stops on. */
function Hopper({ hop: { id, foot, shadow }, box, stands = false, keep, children }: {
  hop: Hop; box: Box; stands?: boolean; keep: KeepOf; children: ReactNode;
}) {
  const [x, y, w, h] = box;
  return (
    <div className={stands ? "board-spot board-prop" : "board-spot"} data-hop={id} style={at(box)}>
      {shadow ? <Picture src={shadow} style={at([0, 0, w, h])} /> : null}
      <div className="board-hop" ref={(el) => keep(id)("prop", el)}
           style={{ ...at([0, 0, w, h]), transformOrigin: `${foot[0] - x}px ${foot[1] - y}px` }}>{children}</div>
    </div>
  );
}

/** The stills at `place` that hop. */
function Hoppers({ art, place, keep }: { art: Art; place: Still["at"]; keep: KeepOf }) {
  return art.still.filter((s) => s.at === place).map(({ hop, box, src }) => (hop ? (
    <Hopper key={hop.id} hop={hop} box={box} stands={place !== "centre"} keep={keep}><Picture src={src} style={at([0, 0, box[2], box[3]])} /></Hopper>
  ) : null));
}

/** Where the thing in window `id` stands, which what lies over it squashes about too. */
const footOf = (art: Art, id: WindowId) => { const [x, y] = hopsOf(art).find((h) => h.id === id)?.foot ?? ORIGIN; return `${x}px ${y}px`; };

/** Where a widget's box stands, `u` px to a board unit, and as `fit` has it: about the same line down the felt. */
function spotStyle(spot: Spot, u: number, fit: Fit | undefined): CSSProperties {
  const [w, h] = spot.draw;
  const { edge, at: from } = edgeOf(spot, w, u);
  const k = fit?.k ?? 1;
  const top = fit ? fit.y + ((spot.hit[1] - h) / 2) * u * k : (spot.y - h / 2) * u;
  const aside = (edge === "right" ? -1 : 1) * ((w * u * (1 - k)) / 2);
  return {
    [edge]: from, top, width: w, height: h, transformOrigin: `${edge} top`, transform: scaled(u * k), ...(aside ? { translate: `${aside}px 0` } : {}),
  };
}
const scaled = (u: number) => (u === 1 ? undefined : `scale(${u})`);

function Slot({ widget, u, fit, spark, keep }: { widget: Widget; u: number; fit: Fit | null | undefined; spark: boolean; keep: Keep }) {
  const hidden = fit === null;
  const { slot, still, parts } = widget;
  const spot = spotOf(widget);
  return (
    <div className="board-slot" data-slot={slot} data-solid={spot.solid && !hidden ? "" : undefined}
         style={{ ...spotStyle(spot, u, fit ?? undefined), visibility: hidden ? "hidden" : undefined }} ref={(el) => keep("slot", el)}>
      <div className="board-press" data-hangs={slot === "E" ? "" : undefined} ref={(el) => keep("press", el)}>
        {still ? <Picture src={still} style={at([0, 0, ...spot.draw])} /> : null}
        <Parts parts={parts.filter((p) => p.at === undefined)} keep={keep} />
      </div>
      {spark ? <TapMark at={spot.spark} /> : null}
    </div>
  );
}

/** The centre art zone at `u` px to a unit (boards.css gives its width). */
const zoneStyle = (u: number): VarStyle => ({ marginTop: -ZONE.up * u, height: (ZONE.up + ZONE.down) * u, "--board-zone": `${ZONE.w * u}px` });

/** The widgets' parts that stand by the centre art zone: over its whole, as its size goes, and at its corners. */
function OverZone({ art, u, keep }: { art: Art; u: number; keep: KeepOf }) {
  const parts = art.widgets.flatMap((w) => w.parts.map((part) => ({ part, keep: keep(w.slot) }))).filter(({ part }) => part.at === "zone" || CORNERS.some((c) => c === part.at));
  if (parts.length === 0) return null;
  const share = ([x, y, w, h]: Box): CSSProperties => ({ left: `${(100 * x) / ZONE.w}%`, top: `${(100 * y) / ZONE_H}%`, width: `${(100 * w) / ZONE.w}%`, height: `${(100 * h) / ZONE_H}%` });
  return (
    <div className="board-zone" style={zoneStyle(u)}>
      {parts.filter(({ part }) => part.at === "zone").map(({ part, keep: k }) => {
        const { box, src } = u === 1 ? part : part.large ?? part;
        return <span key={part.id} className="board-part" data-zone={part.id} ref={(el) => k(part.id, el)} style={share(box)}>{src ? <Picture src={src} /> : null}</span>;
      })}
      {CORNERS.map((c) => (
        <div key={c} className={`board-corner ${c}`} style={{ transform: scaled(u) }}>
          {parts.filter(({ part }) => part.at === c).map(({ part, keep: k }) => <Parts key={part.id} parts={[part]} keep={k} />)}
        </div>))}
    </div>
  );
}

/** The light on the mat, at `u` px to a unit: the whole mat, which a board's CSS masks, and in it the picture. That starts a
 *  picture's height over its own place, so it fills the mat above the cross too. */
function OnFloor({ floor: { src, tile: [w, h], from: [x, y], strength }, u }: { floor: Floor; u: number }) {
  const whole: VarStyle = { opacity: strength, "--unit": `${u}px` };
  return (
    <div className="board-floor" style={whole}>
      <div style={{ top: `calc(var(--board-mid) - ${(h + y) * u}px)`, backgroundImage: `url("${src}")`, backgroundSize: `${w * u}px ${h * u}px`, backgroundPosition: `calc(50% + ${(w / 2 - x) * u}px) 0` }} />
    </div>
  );
}

/** What is under every widget: the still art, the things standing on it and the props to poke. */
function Ground({ art, u, keep }: { art: Art; u: number; keep: KeepOf }) {
  const transform = scaled(u);
  const fixtures = (at: Fixture["at"]) => (art.fixtures ?? []).filter((f) => f.at === at).map((f) => (
    <div key={f.id} data-fixture={f.id}>
      {f.hop ? <Hopper hop={f.hop} box={f.parts[0].box} keep={keep}><Parts parts={f.parts} from={[f.parts[0].box[0], f.parts[0].box[1]]} keep={keep(f.id)} prop /></Hopper>
        : <Parts parts={f.parts} keep={keep(f.id)} prop />}
    </div>));
  return (
    <>
      {art.floor ? <OnFloor floor={art.floor} u={u} /> : null}
      <div className="board-zone" style={zoneStyle(u)}>
        {art.still.filter((s) => s.at === "zone").map((s) => <Picture key={s.src} className="board-field" src={s.src} />)}
        {CORNERS.map((c) => <div key={c} className={`board-corner ${c}`} style={{ transform }}><Stills art={art} place={c} />{fixtures(c)}</div>)}
      </div>
      <div className="board-top" style={{ transform }}><Stills art={art} place="top" /></div>
      <div className="board-centre" style={{ transform }}>
        <Stills art={art} place="ground" />
        <Stills art={art} place="centre" />
        <Hoppers art={art} place="centre" keep={keep} />
        {fixtures("centre")}
        {WINDOW_IDS.map((id) => (
          <Window key={id} id={id}>
            <Stills art={art} place={id} />
            <Hoppers art={art} place={id} keep={keep} />
          </Window>))}
      </div>
    </>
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
  /** Every act is over, on the still pose it was going to. */
  settle(): void;
}

/** How each slot is drawn where its own place is taken; null, not at all. */
export type Fits = Partial<Record<SlotId, Fit | null>>;

interface BoardArtProps { art: Art; u: number; boxOf: (el: Element | null) => Box; fits?: Fits; sparks?: string; handle: Ref<BoardHandle>;
  /** The player's own tap at a spot has started that act of it. */
  onTapped?: ((spot: TapId, act: string) => void) | undefined }

/** The art of a board at `u` px to a unit, its widgets as `fits` has them, and
 *  those in `sparks` show their spark.
 *  `boxOf` measures an element in the felt's own px, for the acts that cross the felt.
 *  Drawn again only when one of these changes: a table draws itself again for every card. */
export const BoardArt = memo(DrawnBoard);

function DrawnBoard({ art, u, boxOf, fits = NONE, sparks = "", handle, onTapped }: BoardArtProps) {
  const root = useRef<HTMLDivElement>(null);
  const centre = useRef<HTMLDivElement>(null);
  const [els] = useState(() => new Map<string, HTMLElement>());
  const runners = useRef(new Map<TapId | FixtureId, WidgetRunner>());
  const measure = useRef({ boxOf, u, fits, onTapped });
  measure.current = { boxOf, u, fits, onTapped };
  const keep = (slot: TapId | FixtureId): Keep => (id, el) => {
    if (el) els.set(`${slot}/${id}`, el);
    else els.delete(`${slot}/${id}`);
  };

  // a layout effect: its cleanup runs while the parts are still there to pose
  useLayoutEffect(() => {
    const own = runners.current;
    const tapped = (spot: TapId) => (act: string) => measure.current.onTapped?.(spot, act);
    const held = art.widgets.flatMap(heldBy);
    for (const w of art.widgets) {
      const places = [...idsOf(w.parts).filter((id) => !held.includes(`${w.slot}/${id}`)), ...heldBy(w)];
      const part = (id: string) => els.get(id.includes("/") ? id : `${w.slot}/${id}`) ?? null;
      /** Px to one of this widget's own units. */
      const unit = () => measure.current.u * (measure.current.fits[w.slot]?.k ?? 1);
      const place = (): Place => {
        const { boxOf: box } = measure.current;
        const k = unit();
        const [sx, sy] = box(part("slot"));
        const [fx, fy, fw, fh] = box(root.current);
        /** The top left of an element, which is the middle of one with no size. */
        const from = (el: Element | null): Point => { const [x, y] = box(el); return [(x - sx) / k, (y - sy) / k]; };
        return { felt: [(fx - sx) / k, (fy - sy) / k, fw / k, fh / k], centre: from(centre.current), window: (id) => from(els.get(`${id}/over`)?.parentElement ?? null) };
      };
      const middleOf = (to: Spark["to"]): Point => {
        const { boxOf: box } = measure.current;
        const k = unit();
        const [sx, sy] = box(part("slot"));
        const [x, y, width, height] = box(els.get(`${to}/${art.fixtures?.find((f) => f.id === to)?.parts[0].id ?? "slot"}`) ?? null);
        return [(x + width / 2 - sx) / k, (y + height / 2 - sy) / k];
      };
      own.set(w.slot, new WidgetRunner(w, places, { part, place, middleOf, tapped: tapped(w.slot), spark: ({ to, how = "sparked" }) => own.get(to)?.cue(how) }));
    }
    for (const f of art.fixtures ?? []) {
      own.set(f.id, new WidgetRunner({ ...f, cooldown: 0 }, idsOf(f.parts), alone((id) => els.get(`${f.id}/${id}`) ?? null)));
    }
    for (const { id, up, over = `${id}/over` } of hopsOf(art)) {
      own.set(id, new WidgetRunner(movesOf(hopping(up)), ["prop", "over"],
        { ...alone((part) => els.get(part === "over" ? over : `${id}/prop`) ?? null), tapped: tapped(id) }));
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
    settle: () => { settleAll(runners.current); },
  }), [els]);

  const mat: VarStyle = { ...(art.ground === undefined ? {} : { background: art.ground }), ...(art.cloth === undefined ? {} : { "--board-cloth": `url(${art.cloth})`, "--board-u": u }) };
  return (
    <div className="board" ref={root} aria-hidden="true" data-cloth={art.cloth === undefined ? undefined : ""} style={mat}>
      <Ground art={art} u={u} keep={keep} />
      <OverZone art={art} u={u} keep={keep} />
      <div className="board-centre" style={{ transform: scaled(u) }} ref={centre}>
        {art.widgets.map((w) => <Parts key={w.slot} parts={w.parts.filter((p) => p.at === "centre")} keep={keep(w.slot)} />)}
        {WINDOW_IDS.map((id) => (
          <Window key={id} id={id}>
            <div className="board-over" ref={(el) => keep(id)("over", el)} style={{ transformOrigin: footOf(art, id) }}>
              {art.widgets.map((w) => <Parts key={w.slot} parts={w.parts.filter((p) => p.at === id)} keep={keep(w.slot)} />)}
            </div>
          </Window>))}
      </div>
      {art.widgets.map((w) => <Slot key={w.slot} widget={w} u={u} fit={fits[w.slot]} spark={sparks.includes(w.slot)} keep={keep(w.slot)} />)}
    </div>
  );
}
