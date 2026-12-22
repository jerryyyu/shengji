// Every board with art keeps to the contract a table draws it by. A new
// art module is held to all of this as soon as the registry names it.
import { describe, expect, it } from "vitest";
import { BOARDS } from "./registry";
import { SLOTS, WINDOW_R, ZONE } from "./slots";
import type { BoardArt, Part, Row, Widget } from "./types";

const PLACE = { felt: [-715, -60, 844, 390], centre: [-293, 90] } as const;
/** The most parts one widget may move, and the most bytes all of a board's inline drawings may take. */
const MAX_PARTS = 32;
const MAX_BYTES = 150_000;
/** The longest act: a lap of the table. */
const MAX_MS = 7200;
const TRANSFORM = /^(none|((translate[XY]?|scale[XY]?|skew[XY]|rotate)\([^()]*\)\s*)+)$/;

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
const sources = (a: BoardArt) => [...a.still.map((s) => s.src),
  ...a.widgets.flatMap((w) => [w.still, ...flat(w.parts).map((p) => p.src)])].filter((s) => s !== undefined);

function widgetProblems(w: Widget): string[] {
  const out: string[] = [];
  const parts = flat(w.parts);
  const ids = parts.map((p) => p.id);
  const known = (where: string, list: string[]) => list.filter((id) => !ids.includes(id)).forEach((id) => out.push(`${where}: no part ${id}`));
  if (new Set(ids).size !== ids.length) out.push("two parts share an id");
  if (ids.length > MAX_PARTS) out.push(`${ids.length} parts`);
  if (ids.includes("slot")) out.push("a part named slot");
  if (!w.states[w.start]) out.push(`starts in ${w.start}, no such state`);
  if (!Object.values(w.states).every((s) => s.on.tap)) out.push("a state a tap does nothing in");
  for (const [name, s] of Object.entries(w.states)) {
    known(`state ${name}`, Object.keys(s.pose));
    for (const step of Object.values(s.on)) if (!w.acts[step.act] || !w.states[step.to]) out.push(`${name}: ${step.act} to ${step.to}`);
  }
  for (const [name, a] of Object.entries(w.acts)) {
    if (!(a.ms > 0 && a.ms <= MAX_MS)) out.push(`${name} runs ${a.ms} ms`);
    known(`act ${name}`, [...Object.keys(a.rows), ...Object.keys(a.still?.pose ?? {})]);
    for (const [id, rows] of Object.entries(a.rows)) {
      const list: readonly Row[] = typeof rows === "function" ? rows(PLACE) : rows;
      if (!list.length) out.push(`${name}/${id}: no rows`);
      if (list.some(([ms], i) => ms < 0 || ms > a.ms || (i > 0 && ms < list[i - 1][0]))) out.push(`${name}/${id}: times out of order`);
      for (const [, t] of list) if (t !== null && !TRANSFORM.test(t)) out.push(`${name}/${id}: ${t}`);
    }
  }
  return out;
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
      expect(SLOTS[w.slot]).toBeDefined();
      expect([w.names.en, widgetProblems(w)]).toEqual([w.names.en, []]);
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

  it("each window prop is drawn about its own middle, within the window's reach", async () => {
    for (const { box: [x, y, w, h], at } of (await load()).still.filter((p) => p.at.startsWith("window-"))) {
      expect([at, Math.min(x, y) >= -WINDOW_R, Math.max(x + w, y + h) <= WINDOW_R]).toEqual([at, true, true]);
    }
  });

  it("its centre art stays in the centre art zone", async () => {
    for (const s of (await load()).still.filter((p) => p.at === "centre")) {
      const [x, y, w, h] = s.box;
      expect(x >= -ZONE.w / 2 && x + w <= ZONE.w / 2 && y >= -ZONE.up && y + h <= ZONE.down).toBe(true);
    }
  });
});
