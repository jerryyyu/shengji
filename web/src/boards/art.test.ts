// Every board with art keeps to the contract a table draws it by. A new
// art module is held to all of this as soon as the registry names it.
import { describe, expect, it } from "vitest";
import { BOARDS } from "./registry";
import { WINDOW_BOX, ZONE, spotOf } from "./slots";
import type { BoardArt, Part, Row, Step, Widget } from "./types";

const PLACE = { felt: [-715, -60, 844, 390], centre: [-293, 90] } as const;
/** The most parts one widget may move, and the most bytes all of a board's inline drawings may take. */
const MAX_PARTS = 40;
const MAX_BYTES = 150_000;
/** The longest act: a lap of the table. */
const MAX_MS = 7200;
const TRANSFORM = /^(none|((translate[XY]?|scale[XY]?|skew[XY]|rotate)\([^()]*\)\s*)+)$/;

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
const sources = (a: BoardArt) => [...a.still.map((s) => s.src),
  ...a.widgets.flatMap((w) => [w.still, ...flat(w.parts).map((p) => p.src)])].filter((s) => s !== undefined);

/** What is wrong with one part's rows in an act `ms` long. */
function rowProblems(rows: readonly Row[], ms: number): string[] {
  const late = rows.some(([at], i) => at < 0 || at > ms || (i > 0 && at < rows[i - 1][0]));
  const odd = rows.map(([, t]) => t).filter((t) => t !== null && !TRANSFORM.test(t));
  return [...(rows.length ? [] : ["no rows"]), ...(late ? ["times out of order"] : []), ...odd.map((t) => `transform ${t}`)];
}

function widgetProblems(w: Widget): string[] {
  const ids = flat(w.parts).map((p) => p.id);
  const acts = Object.entries(w.acts);
  const hidden = Object.entries(w.states[w.start]?.pose ?? {}).filter(([, p]) => p.opacity === 0).map(([id]) => id);
  const steps = Object.values(w.states).flatMap((s) => Object.values(s.on));
  const named = [...Object.values(w.states).flatMap((s) => Object.keys(s.pose)),
    ...acts.flatMap(([, a]) => [...Object.keys(a.rows), ...Object.keys(a.still?.pose ?? {})])];
  const rules: [string, boolean][] = [
    ["two parts share an id", new Set(ids).size !== ids.length],
    [`${ids.length} parts`, ids.length > MAX_PARTS],
    ["a part named slot", ids.includes("slot")],
    [`starts in ${w.start}, no such state`, !(w.start in w.states)],
    [`opens a festival in ${w.festive}, no such state`, w.festive !== undefined && !(w.festive in w.states)],
    ["a state a tap does nothing in", Object.values(w.states).some((s) => !s.on.tap)],
    ["a step to an act or a state it does not have", steps.some((s) => !(s.act in w.acts) || !(s.to in w.states))],
    ["a pose or act of a part it does not have", named.some((id) => !ids.includes(id))],
    // held still, an act must say how each part stands that rests hidden: one it leaves out is shown
    ["a hidden part a still act does not place", acts.some(([, a]) => a.still && hidden.some((id) => !(id in a.still!.pose)))],
    ["an act too long", acts.some(([, a]) => !(a.ms > 0 && a.ms <= MAX_MS))],
  ];
  return [...rules.filter(([, bad]) => bad).map(([why]) => why),
    ...acts.flatMap(([name, a]) => Object.entries(a.rows).flatMap(([id, rows]) =>
      rowProblems(typeof rows === "function" ? rows(PLACE) : rows, a.ms).map((p) => `${name}/${id}: ${p}`)))];
}

describe.each(BOARDS.filter((b) => b.drawn.kind === "art"))("$id's art", ({ drawn }) => {
  const load = async (): Promise<BoardArt> => {
    if (drawn.kind !== "art") throw new Error("no art");
    return (await drawn.load()).default;
  };

  it("each widget has its own slot, and states and acts that name only its parts", async () => {
    const { widgets } = await load();
    expect(new Set(widgets.map((w) => w.slot)).size).toBe(widgets.length);
    for (const w of widgets) {
      const { draw, hit } = spotOf(w);
      expect(hit[0] >= draw[0] && hit[1] >= draw[1] && hit[0] >= 44 && hit[1] >= 44).toBe(true);
      expect([w.names.en, widgetProblems(w)]).toEqual([w.names.en, []]);
    }
  });

  it("a widget sets off only another that answers it", async () => {
    const { widgets } = await load();
    for (const w of widgets) {
      for (const { act, sparks } of Object.values(w.states).flatMap((s): Step[] => Object.values(s.on))) {
        if (!sparks) continue;
        const other = widgets.find((x) => x.slot === sparks.slot && x !== w);
        expect(other && Object.values(other.states).some((s) => s.on.sparked)).toBe(true);
        expect(sparks.at >= 0 && sparks.at <= w.acts[act].ms).toBe(true);
      }
    }
  });

  it("its pictures are small, still and self-contained", async () => {
    const all = sources(await load());
    expect(all.join("").length).toBeLessThan(MAX_BYTES);
    for (const src of all) {
      const text = decodeURIComponent(src);
      expect(text).not.toMatch(/<(script|foreignObject|animate|filter|image|text)\b|mix-blend-mode|(?:href|src)\s*=|url\((?!#)/i);
    }
  });

  it("each window prop is a picture of the one size about its own middle", async () => {
    const half = WINDOW_BOX / 2;
    for (const { box, at } of (await load()).still.filter((p) => p.at.startsWith("window-"))) {
      expect([at, ...box]).toEqual([at, -half, -half, WINDOW_BOX, WINDOW_BOX]);
    }
  });

  it("its centre art stays in the centre art zone", async () => {
    const EDGE = 1; // half an outline
    for (const s of (await load()).still.filter((p) => p.at === "centre")) {
      const [x, y, w, h] = s.box;
      expect(x >= -ZONE.w / 2 && x + w <= ZONE.w / 2 && y >= -ZONE.up - EDGE && y + h <= ZONE.down).toBe(true);
    }
  });
});
