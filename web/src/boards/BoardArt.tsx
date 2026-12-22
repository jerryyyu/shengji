// A board's pictures: its still art, its rail and its widgets, under
// everything else on the felt. It takes no taps itself; whoever draws it
// (the table, the Collection's stage) hears them and tells the runners.
import { useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import type { CSSProperties, Ref } from "react";
import { SLOTS, WINDOWS, ZONE } from "./slots";
import { WidgetRunner } from "./runner";
import type { TableBoard } from "./registry";
import type { BoardArt as Art, Box, Cue, Part, Place, SlotId, Still, Widget, WindowId } from "./types";
import "./boards.css";

const loaded = new Map<string, Art>();

/** `board`'s art once it has loaded; null before, and for a board with none
 *  (or whose art could not be read: its mat is a whole table by itself). */
export function useArt(board: TableBoard): Art | null {
  const [, setN] = useState(0);
  const drawn = board.drawn;
  useEffect(() => {
    if (drawn.kind !== "art" || loaded.has(board.id)) return;
    let live = true;
    drawn.load().then((m) => { loaded.set(board.id, m.default); if (live) setN((n) => n + 1); }, () => {});
    return () => { live = false; };
  }, [board.id, drawn]);
  return drawn.kind === "art" ? loaded.get(board.id) ?? null : null;
}

const at = ([x, y, w, h]: Box, [ox, oy]: readonly [number, number] = [0, 0]): CSSProperties =>
  ({ left: x - ox, top: y - oy, width: w, height: h });

function Picture({ src, style, className }: { src: string; style?: CSSProperties; className?: string }) {
  return <img className={className} src={src} style={style} alt="" draggable={false} />;
}

function Parts({ parts, from = [0, 0], keep }: {
  parts: readonly Part[]; from?: readonly [number, number]; keep: (id: string, el: HTMLElement | null) => void;
}) {
  return parts.map((p) => {
    const [x, y, w, h] = p.box;
    const [ox, oy] = p.origin ?? [x + w / 2, y + h / 2];
    return (
      <span key={p.id} className="board-part" ref={(el) => keep(p.id, el)}
            style={{ ...at(p.box, from), transformOrigin: `${ox - x}px ${oy - y}px` }}>
        {p.src ? <Picture src={p.src} /> : null}
        {p.parts ? <Parts parts={p.parts} from={[x, y]} keep={keep} /> : null}
      </span>
    );
  });
}

const idsOf = (parts: readonly Part[]): string[] => parts.flatMap((p) => [p.id, ...idsOf(p.parts ?? [])]);
const CORNERS = ["tl", "tr", "bl", "br"] as const;
const WINDOW_IDS = Object.keys(WINDOWS) as WindowId[];
const stills = (art: Art, place: Still["at"], [x, y]: readonly [number, number] = [0, 0]) => art.still.filter((s) => s.at === place).map((s) => (
  <Picture key={place + s.src} src={s.src} style={{ ...at(s.box, [-x, -y]), ...(s.opacity === undefined ? {} : { opacity: s.opacity }) }} />));

/** Where `slot`'s box stands, `u` px to a board unit. */
function slotStyle(slot: SlotId, u: number): CSSProperties {
  const { side, x, y, draw: [w, h] } = SLOTS[slot];
  return {
    [side]: `calc(var(--safe-${side === "left" ? "l" : "r"}, 0px) + ${(x - w / 2) * u}px)`, top: (y - h / 2) * u,
    width: w, height: h, transformOrigin: `${side} top`, transform: u === 1 ? undefined : `scale(${u})`,
  };
}

/** A picture's or anchor's box in the felt's own px, whatever turns or scales the page. */
export type BoxOf = (el: Element) => Box;

export interface BoardHandle {
  /** The widget in `slot` was tapped: whether it answered. */
  tap(slot: SlotId): boolean;
  cue(name: Cue): void;
  /** Ends every act at once. */
  settle(): void;
}

/** The art of a board at `u` px to a unit; `hidden` slots are not drawn.
 *  `boxOf` measures an element in the felt's px, for the acts that cross the felt. */
export function BoardArt({ art, u, boxOf, hidden = "", handle }: {
  art: Art; u: number; boxOf: BoxOf; hidden?: string; handle: Ref<BoardHandle>;
}) {
  const root = useRef<HTMLDivElement>(null);
  const centre = useRef<HTMLDivElement>(null);
  const [els] = useState(() => new Map<string, HTMLElement>());
  const runners = useRef(new Map<SlotId, WidgetRunner>());
  const measure = useRef({ boxOf, u });
  measure.current = { boxOf, u };
  const key = (w: Widget, id: string) => `${w.slot}/${id}`;
  const keep = useMemo(() => new Map(art.widgets.map((w) => [w.slot, (id: string, el: HTMLElement | null) => {
    if (el) els.set(key(w, id), el);
    else els.delete(key(w, id));
  }])), [art, els]);

  useEffect(() => {
    const own = runners.current;
    for (const w of art.widgets) {
      const place = (): Place => {
        const { boxOf: box, u: k } = measure.current;
        const slot = box(els.get(key(w, "slot"))!);
        const felt = box(root.current!);
        const c = box(centre.current!);
        return { felt: [(felt[0] - slot[0]) / k, (felt[1] - slot[1]) / k, felt[2] / k, felt[3] / k],
                 centre: [(c[0] - slot[0]) / k, (c[1] - slot[1]) / k] };
      };
      own.set(w.slot, new WidgetRunner(w, idsOf(w.parts), (id) => els.get(key(w, id)) ?? null, place));
    }
    // a page no longer shown holds nothing mid-act
    const seen = () => { if (document.visibilityState === "hidden") for (const r of own.values()) r.settle(); };
    document.addEventListener("visibilitychange", seen);
    return () => {
      document.removeEventListener("visibilitychange", seen);
      for (const r of own.values()) r.settle();
      own.clear();
    };
  }, [art, els]);

  useImperativeHandle(handle, () => ({
    tap: (slot) => runners.current.get(slot)?.tap() ?? false,
    cue: (name) => { if (document.visibilityState !== "hidden") for (const r of runners.current.values()) r.cue(name); },
    settle: () => { for (const r of runners.current.values()) r.settle(); },
  }), []);

  const scale = u === 1 ? undefined : `scale(${u})`;
  return (
    <div className="board" ref={root} aria-hidden="true">
      <div className="board-zone" style={{ marginTop: -ZONE.up * u, height: (ZONE.up + ZONE.down) * u, "--board-zone": `${ZONE.w * u}px` } as CSSProperties}>
        {art.still.filter((s) => s.at === "zone").map((s) => <Picture key={s.src} className="board-field" src={s.src} />)}
        {CORNERS.map((c) => <div key={c} className={`board-corner ${c}`} style={{ transform: scale }}>{stills(art, c)}</div>)}
      </div>
      <div className="board-centre" style={{ transform: scale }}>{stills(art, "centre")}{WINDOW_IDS.map((w) => stills(art, w, WINDOWS[w]))}</div>
      <div className="board-rail" />
      <div className="board-centre" style={{ transform: scale }} ref={centre}>
        {art.widgets.map((w) => <Parts key={w.slot} parts={w.parts.filter((p) => p.at === "centre")} keep={keep.get(w.slot)!} />)}
      </div>
      {art.widgets.map((w) => (
        <div key={w.slot} className="board-slot" data-slot={w.slot} data-solid={SLOTS[w.slot].solid && !hidden.includes(w.slot) ? "" : undefined}
             style={{ ...slotStyle(w.slot, u), ...(hidden.includes(w.slot) ? { visibility: "hidden" } : {}) }}
             ref={(el) => keep.get(w.slot)!("slot", el)}>
          {w.still ? <Picture src={w.still} style={at([0, 0, ...SLOTS[w.slot].draw])} /> : null}
          <Parts parts={w.parts.filter((p) => p.at !== "centre")} keep={keep.get(w.slot)!} />
        </div>
      ))}
    </div>
  );
}
