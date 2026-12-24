// A board as its Collection tile draws it: the middle of its table alone,
// with its own lights out, and its own act of lighting them made short enough
// for a tap. The table's runner plays it; nothing here moves by itself.
import { heldAt } from "./moves";
import { idsOf } from "./props";
import type { Act, BoardArt, Fixture, Pose, Row, SlotId, Step, Widget } from "./types";

/** Ms from a tap on a tile to its last move. */
export const TILE_MS = 1250;

export interface TileArt {
  /** Not the one on the stage; and the one that is, which a tap on `slot` lights again from the dark. */
  rest: BoardArt;
  lit: BoardArt;
  slot: SlotId;
}

/** Whether a tile shows what stands `at`: not what hangs in a widget's own slot, nor a prop in its window. */
const shown = ({ at }: { at?: string | undefined }): boolean => at !== undefined && !at.startsWith("window-");
const lastOf = (rows: readonly Row[]): number => rows[rows.length - 1][0];
const listsOf = (act: Act): (readonly [string, readonly Row[]])[] => Object.entries(act.rows).flatMap(([id, rows]) => (typeof rows === "function" ? [] : [[id, rows] as const]));

/** The rows of `act` for `ids`, from `from` ms on, at `k` of their length. */
const brisk = (act: Act, k: number, ids: readonly string[], from: number): Record<string, readonly Row[]> => {
  const pose: Pose = from > 0 ? heldAt(act.rows, from, 0).pose : {};
  return Object.fromEntries(listsOf(act).filter(([id, list]) => ids.includes(id) && lastOf(list) > from).map(([id, list]) => {
    const stands: Row = [from, pose[id]?.transform ?? null, pose[id]?.opacity ?? null];
    const later = from > 0 ? [stands, ...list.filter(([ms]) => ms > from)] : list;
    return [id, later.map(([ms, ...rest]): Row => [(ms - from) * k, ...rest])];
  }));
};

/** A small thing the lights reach, `at` ms into them, with the act and state it answers them with. */
interface Reached { thing: Fixture; at: number; act: Act; to: string }
const reachedBy = (step: Step, fixtures: readonly Fixture[]): Reached[] => (step.sparks ?? []).flatMap(({ to, how = "sparked", at }) => {
  const thing = fixtures.find((f) => f.id === to);
  const answer = thing?.states[thing.start].on[how];
  return thing && answer && typeof at === "number" ? [{ thing, at, act: thing.acts[answer.act], to: answer.to }] : [];
});
/** What is named for one of `thing`'s parts, named as another widget names it. */
const named = <T,>(thing: Fixture, all: readonly (readonly [string, T])[]): [string, T][] => all.map(([id, one]) => [`${thing.id}/${id}`, one]);

/** The widget that lights the middle, playing with its own what crosses that and what the light reaches: one act, so
 *  a second tap begins all of it from the dark. `k` is its share of the table's length. */
function lightsOf(lead: Widget, step: Step, { k, reached, passes }: { k: number; reached: readonly Reached[]; passes: BoardArt["passes"] }): Widget {
  const { parts: crossing = [], rows: crosses = {}, under = false } = passes ?? {};
  const from = lead.heroFrom ?? 0;
  const parts = lead.parts.filter(shown);
  const act = lead.acts[step.act];
  const unseen: Pose = Object.fromEntries(crossing.map(({ id }) => [id, { opacity: 0 }]));
  const posed = (own: Pose, state: (r: Reached) => string): Pose =>
    ({ ...own, ...unseen, ...Object.fromEntries(reached.flatMap((r) => named(r.thing, Object.entries(r.thing.states[state(r)].pose)))) });
  const later = reached.flatMap(({ thing, at, act: its }) => named(thing, listsOf(its).map(([id, rows]) =>
    [id, rows.map(([ms, to, opacity = null, ease = its.ease ?? "ease-in-out"]): Row => [(at + ms) * k, to, opacity, ease])] as const)));
  const on = { tap: { act: "light", to: "lit" } };
  return {
    slot: lead.slot, names: lead.names, parts: under ? [...crossing, ...parts] : [...parts, ...crossing], start: "rest", cooldown: 0, ...(lead.lean ? { lean: true } : {}),
    states: {
      rest: { pose: posed({ ...lead.states[lead.start].pose, ...(from > 0 ? heldAt(act.rows, from, 0).pose : {}) }, (r) => r.thing.start), on },
      lit: { pose: posed(lead.states[step.to].pose, (r) => r.to), on },
    },
    acts: { light: { ms: TILE_MS, ...(act.ease ? { ease: act.ease } : {}), rows: { ...brisk(act, k, idsOf(parts), from), ...Object.fromEntries(later), ...crosses } } },
  };
}

type Stands = Pick<Widget, "start" | "states" | "acts">;
/** What stays as it is in `state`, and answers nothing. */
const still = (w: Stands, state = w.start): Stands => ({ start: "still", acts: {}, states: { still: { pose: w.states[state].pose, on: {} } } });

/** `art`'s tile, or null for one with no widget that lights its middle (`Widget.heroCentre`). */
export function tileOf(art: BoardArt): TileArt | null {
  const lead = art.widgets.find((w) => w.heroCentre);
  const step = lead?.states[lead.start].on.tap;
  if (!lead || !step) return null;
  const { fixtures = [], passes } = art;
  const reached = reachedBy(step, fixtures);
  const ids = idsOf(lead.parts.filter(shown));
  const ends = [
    ...listsOf(lead.acts[step.act]).filter(([id]) => ids.includes(id)).map(([, rows]) => lastOf(rows) - (lead.heroFrom ?? 0)),
    ...reached.flatMap(({ act, at }) => listsOf(act).map(([, rows]) => at + lastOf(rows))),
  ];
  const lights = lightsOf(lead, step, { k: TILE_MS / Math.max(...ends), reached, passes });
  const looks = (start: "rest" | "lit"): BoardArt => ({
    ...art, still: art.still.filter(shown),
    fixtures: fixtures.map((f) => ({ ...f, ...still(f, start === "lit" ? reached.find(({ thing }) => thing === f)?.to : f.start) })),
    widgets: art.widgets.map((w) => (w === lead ? { ...lights, start } : { slot: w.slot, names: w.names, cooldown: 0, parts: w.parts.filter(shown), ...still(w) })).filter((w) => w.parts.length > 0),
  });
  return { rest: looks("rest"), lit: looks("lit"), slot: lead.slot };
}
