// Every board with art keeps to the contract a table draws it by. A new
// art module is held to all of this as soon as the registry names it.
import { describe, expect, it } from "vitest";
import classic from "./art/classic";
import inkwash from "./art/inkwash";
import koi from "./art/koi";
import market from "./art/market";
import moon from "./art/moon";
import newyear from "./art/newyear";
import standIn from "./art/standIn";
import teahouse from "./art/teahouse";
import winter from "./art/winter";
import { hopping, hopsOf } from "./props";
import { BOARDS } from "./registry";
import type { Moves } from "./runner";
import { WINDOW_BOX, ZONE, spotOf } from "./slots";
import type { BoardArt, Part, Place, Row, SetOff, Step, Widget } from "./types";

const PLACE: Place = { felt: [-715, -46, 844, 390], centre: [-293, 104], window: () => [-165, 20] };
/** The most parts one widget may move, and the most bytes all of a board's inline drawings may take.
 *  Night Market's lights come near it: sixteen lamps, eight sides of the sign, and what of them lies in the puddles. */
const MAX_PARTS = 48;
const MAX_BYTES = 150_000;
/** The longest act: a lap of the table. */
const MAX_MS = 7200;
/** The longest a part may play on once its act is over. */
const MAX_TRAIL = 1200;
const MAX_HOP_MS = 400;
const TRANSFORM = /^(none|((translate[XY]?|scale[XY]?|skew[XY]|rotate)\([^()]*\)\s*)+)$/;

/** Water on Night Market's street: flat on the ground, it may lie under a hand or beside a widget, so it has a wider zone. */
const PUDDLE = /market\/wet_/;

const flat = (parts: readonly Part[]): Part[] => parts.flatMap((p) => [p, ...flat(p.parts ?? [])]);
const sources = (a: BoardArt) => [...a.still.flatMap((s) => [s.src, s.hop?.shadow]),
  ...(a.fixtures ?? []).flatMap((f) => [f.hop?.shadow, ...flat(f.parts).map((p) => p.src)]),
  ...a.widgets.flatMap((w) => [w.still, ...flat(w.parts).map((p) => p.src)])].filter((s) => s !== undefined);

const tiles = (a: BoardArt) => [a.cloth, ...a.widgets.flatMap((w) => flat(w.parts).map((p) => p.cloth))].filter((s) => s !== undefined);

/** What is wrong with one part's rows in an act `ms` long. */
function rowProblems(rows: readonly Row[], ms: number): string[] {
  const late = rows.some(([at], i) => at < 0 || at > ms + MAX_TRAIL || (i > 0 && at < rows[i - 1][0]));
  const odd = rows.map(([, t]) => t).filter((t) => t !== null && !TRANSFORM.test(t));
  return [...(rows.length ? [] : ["no rows"]), ...(late ? ["times out of order"] : []), ...odd.map((t) => `transform ${t}`)];
}

/** What is wrong with how something moves, which every state must answer `asked`. */
function movesProblems(w: Moves, parts: readonly Part[], asked: "tap" | "sparked" = "tap"): string[] {
  const ids = flat(parts).map((p) => p.id);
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
    [`a state a ${asked} does nothing in`, Object.values(w.states).some((s) => !s.on[asked])],
    ["a step to an act or a state it does not have", steps.some((s) => !(s.act in w.acts) || !(s.to in w.states))],
    ["a pose or act of a part it does not have", named.some((id) => !id.includes("/") && !ids.includes(id))],
    // held still, an act must say how each part stands that rests hidden: one it leaves out is shown
    ["a hidden part a still act does not place", acts.some(([, a]) => a.still && hidden.some((id) => !(id in a.still!.pose)))],
    ["an act too long", acts.some(([, a]) => !(a.ms > 0 && a.ms <= MAX_MS))],
  ];
  return [...rules.filter(([, bad]) => bad).map(([why]) => why),
    ...acts.flatMap(([name, a]) => Object.entries(a.rows).flatMap(([id, rows]) =>
      rowProblems(typeof rows === "function" ? rows(PLACE) : rows, a.ms).map((p) => `${name}/${id}: ${p}`)))];
}

/** Whether something with these states, in one of them, answers being set off as `how` says. */
const takes = (states: Widget["states"] = {}, how: SetOff = "sparked") => Object.values(states).some((s) => s.on[how]);

it.each([[winter, ["prop-snowman", "window-tl", "window-tr", "window-br", "window-bl"]], [newyear, ["window-tl", "window-tr", "window-bl", "window-br"]],
  [market, ["window-tl", "window-tr", "window-bl", "window-br"]], [koi, ["prop-lowerRight", "prop-lowerLeft", "prop-upperLeft", "prop-upperRight"]], 
  [moon, ["prop-lantern", "prop-far", "prop-tea", "prop-cakes"]], [teahouse, ["window-tr", "window-br", "window-bl", "window-tl"]],
  [inkwash, ["window-tr", "window-br", "window-bl", "window-tl"]], [classic, []]] as const)(
  "every small still thing on a board hops: %#", (art, ids) => expect(hopsOf(art).map((h) => h.id)).toEqual(ids));

/** Every drawn board, and the one the tests draw, which has a part of every kind. */
const DRAWN = [...BOARDS, { id: "the stand-in", drawn: { kind: "art", load: async () => ({ default: standIn }) } } as const].filter((b) => b.drawn.kind !== "undrawn");

it("Classic Felt, which every player has, answers a tap and nothing the game does", () => {
  const answers = classic.widgets.flatMap((w) => Object.values(w.states).flatMap((s) => Object.keys(s.on)));
  expect(new Set(answers)).toEqual(new Set(["tap"]));
});

describe.each(DRAWN)("$id's art", ({ drawn }) => {
  const load = async (): Promise<BoardArt> => {
    if (drawn.kind === "undrawn") throw new Error("no art");
    return (await drawn.load()).default;
  };

  it("each widget has its own slot, and states and acts that name only its parts", async () => {
    const { widgets } = await load();
    expect(new Set(widgets.map((w) => w.slot)).size).toBe(widgets.length);
    for (const w of widgets) {
      const { draw, hit } = spotOf(w);
      expect(hit[0] >= draw[0] && hit[1] >= draw[1] && hit[0] >= 44 && hit[1] >= 44).toBe(true);
      expect([w.names.en, movesProblems(w, w.parts)]).toEqual([w.names.en, []]);
    }
  });

  it("moves another widget's part only where that widget never does", async () => {
    const { widgets } = await load();
    for (const w of widgets) {
      for (const id of new Set(Object.values(w.acts).flatMap((a) => Object.keys(a.rows)).filter((n) => n.includes("/")))) {
        const [slot, part] = id.split("/");
        const other = widgets.find((o) => o.slot === slot && o !== w);
        expect([id, flat(other?.parts ?? []).some((p) => p.id === part)]).toEqual([id, true]);
        expect(Object.values(other!.acts).some((a) => part in a.rows)).toBe(false);
      }
    }
  });

  it("a lean widget's parts end each act as its next state has them", async () => {
    const { widgets } = await load();
    /** How bright `id` stands: as `state` of its own widget has it, or as every state of the other it belongs to does. */
    const bright = (w: Widget, state: string, id: string) => {
      const [slot, part] = id.split("/");
      const poses = part ? Object.values(widgets.find((o) => o.slot === slot)?.states ?? {}).map((s) => s.pose[part]) : [w.states[state].pose[id]];
      const all = new Set(poses.map((p) => p?.opacity ?? 1));
      return all.size === 1 ? [...all][0] : [...all];
    };
    const steps = widgets.filter((w) => w.lean).flatMap((w) => Object.values(w.states).flatMap((s): Step[] => Object.values(s.on)).map((step) => ({ w, step })));
    for (const { w, step: { act, to } } of steps) {
      const { ms, rows } = w.acts[act];
      const ends = Object.entries(rows).map(([id, r]) => { const list = typeof r === "function" ? r(PLACE) : r; return { id, last: list[list.length - 1] }; });
      // one whose rows last the whole act may be put aside as it ends
      for (const { id, last: [at, , opacity] } of ends) if (typeof opacity === "number" && at < ms) expect([act, id, opacity]).toEqual([act, id, bright(w, to, id)]);
    }
  });

  it("each small thing hops low and once, over a shadow of its own that stays", async () => {
    const art = await load();
    const hops = hopsOf(art);
    expect(new Set(hops.map((h) => h.id)).size).toBe(hops.length);
    for (const { id, up, over } of hops) {
      const { act } = hopping(up);
      expect([id, up >= 5 && up <= 8 && act.ms <= MAX_HOP_MS]).toEqual([id, true]);
      expect(Object.values(act.rows).flatMap((rows) => rowProblems(typeof rows === "function" ? rows(PLACE) : rows, act.ms))).toEqual([]);
      const [slot, part] = over?.split("/") ?? [];
      // and knows what it lies on, so a table that stands the thing elsewhere takes it along
      if (over) expect(flat(art.widgets.find((w) => w.slot === slot)?.parts ?? []).find((p) => p.id === part)?.on).toBe(id);
    }
  });

  it("each small thing has a shadow, unless it is in the air", async () => {
    const bare = hopsOf(await load()).filter(({ shadow, floats }) => (shadow === undefined) !== (floats === true));
    expect(bare.map(({ id }) => id)).toEqual([]);
  });

  it("a widget sets off only another, or a fixture, that answers it, within its act", async () => {
    const { widgets, fixtures = [] } = await load();
    const answers = new Map<string, Moves["states"]>([...widgets.map((w) => [w.slot, w.states] as const), ...fixtures.map((f) => [f.id, f.states] as const)]);
    for (const w of widgets) {
      for (const { act, sparks = [] } of Object.values(w.states).flatMap((s): Step[] => Object.values(s.on))) {
        for (const { to, at, how } of sparks) {
          expect(to !== w.slot && takes(answers.get(to), how)).toBe(true);
          const ms = typeof at === "number" ? at : at([-63, 172], PLACE);
          expect(ms >= 0 && ms <= w.acts[act].ms).toBe(true);
        }
      }
    }
  });

  it("each fixture has its own name, one start, and moves only parts of its own", async () => {
    const { fixtures = [] } = await load();
    expect(new Set(fixtures.map((f) => f.id)).size).toBe(fixtures.length);
    for (const f of fixtures) expect([f.id, movesProblems({ ...f, cooldown: 0 }, f.parts, "sparked")]).toEqual([f.id, []]);
  });

  it("its pictures are small, still and self-contained", async () => {
    const art = await load();
    // the tiles an art lays are small pictures of their own
    for (const tile of tiles(art)) expect(tile).toMatch(/\.webp$|^data:image\/webp;base64,/);
    const all = sources(art);
    expect([...all, ...tiles(art)].join("").length).toBeLessThan(MAX_BYTES);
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
      if (PUDDLE.test(s.src)) { expect(x >= -270 && x + w <= 270 && y >= -ZONE.up && y + h <= 150).toBe(true); continue; }
      expect(x >= -ZONE.w / 2 && x + w <= ZONE.w / 2 && y >= -ZONE.up - EDGE && y + h <= ZONE.down).toBe(true);
    }
  });
});
