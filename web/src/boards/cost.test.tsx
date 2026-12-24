// What a board may cost a player, where it can be held without a browser:
// nothing at rest, nothing left behind, no other board's art, and a size.
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";
import { act, createRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameState } from "../protocol";
import { BoardArt } from "./BoardArt";
import type { BoardHandle } from "./BoardArt";
import TableBoard from "./TableBoard";
import { BOARDS } from "./registry";
import type { TableBoard as Board } from "./registry";
import type { BoardArt as Art, Box, Cue } from "./types";

/** Every board with art here, one still being made too. */
const PLAYED = BOARDS.filter((b) => b.drawn.kind !== "undrawn");
const LONG = 20_000;
/** The moves asked for: when each is over, by itself or cancelled. */
const moves = new Map<object, number>();
const moving = () => [...moves.values()].filter((end) => end > performance.now()).length;
const real = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
const artOf = async ({ drawn }: Board): Promise<Art> => {
  if (drawn.kind === "undrawn") throw new Error("no art");
  return (await drawn.load()).default;
};
const FELT: Box = [0, 0, 844, 390];
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  moves.clear();
  Element.prototype.animate = function (_, timing) {
    const { delay = 0, duration = 0 } = typeof timing === "object" ? timing : { duration: timing };
    const run = { cancel: () => { moves.delete(run); } };
    moves.set(run, performance.now() + delay + Number(duration));
    return run as unknown as Animation;
  };
  // jsdom draws on no canvas: every call answers, and draws nothing
  const pen: object = new Proxy({}, { get: (_, name) => (name === "canvas" ? { width: 0, height: 0 } : () => pen), set: () => true });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(pen as CanvasRenderingContext2D);
  vi.stubGlobal("Path2D", class { moveTo() {} lineTo() {} closePath() {} });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (real) Object.defineProperty(Element.prototype, "animate", real);
  else Reflect.deleteProperty(Element.prototype, "animate");
});

/** Px of canvas still held. */
const canvases = () => [...host.querySelectorAll("canvas")].reduce((n, c) => n + c.width * c.height, 0);

describe.each(PLAYED)("$id", (board) => {
  const draw = async () => {
    const art = await artOf(board);
    const handle = createRef<BoardHandle>();
    vi.useFakeTimers();
    act(() => root.render(<BoardArt art={art} u={1} handle={handle} boxOf={(el) => (el ? FELT : [0, 0, 0, 0])} />));
    return { art, handle: handle.current! };
  };
  const nothing = () => expect({ moving: moving(), waiting: vi.getTimerCount(), canvases: canvases() }).toEqual({ moving: 0, waiting: 0, canvases: 0 });

  it("asks for nothing once drawn, nor after each act of each widget, nor after each moment of the game", async () => {
    const { art, handle } = await draw();
    nothing();
    const cues: Cue[] = ["won", "trick20", "deal"];
    const all = [...art.widgets.flatMap(({ slot, states }) => Object.keys(states).map(() => () => { handle.tap(slot); })),
      ...cues.map((cue) => () => { handle.cue(cue); })];
    for (const go of all) {
      go();
      vi.advanceTimersByTime(LONG);
      nothing();
    }
  });

  it.each([["the page is hidden", true], ["the table is left", false]])("stops at once when %s mid-act", async (_, hides) => {
    const { art, handle } = await draw();
    for (const { slot } of art.widgets) handle.tap(slot);
    vi.advanceTimersByTime(400);
    expect(moving()).toBeGreaterThan(0);
    if (hides) {
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
    } else act(() => root.unmount());
    nothing();
  });
});

const STATE = { room: "AB", you: 0, phase: "play", turn: 1, passed: [], last_trick: null, tricks_done: 3, round_result: null,
  players: [0, 1, 2, 3].map((seat) => ({ seat, name: `P${seat}`, is_bot: true, team: seat % 2 })) } as unknown as GameState;
/** A table with `board` on it, or none. */
async function table(board: Board | null, state = STATE): Promise<void> {
  for (const name of ["offsetWidth", "offsetHeight"] as const) vi.spyOn(HTMLElement.prototype, name, "get").mockReturnValue(390);
  await act(async () => { root.render(<div className="table-screen"><div className="felt">{board ? <TableBoard board={board} state={state} /> : null}</div></div>); });
  if (board) await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
}

it("a card played does not draw the board again", async () => {
  const [board] = PLAYED;
  const art = await artOf(board);
  const { still } = art;
  let drawn = 0;
  Object.defineProperty(art, "still", { configurable: true, get: () => { drawn++; return still; } });
  try {
    await table(board);
    const first = drawn;
    for (const turn of [2, 3, 0]) await table(board, { ...STATE, turn });
    expect([first > 0, drawn - first]).toEqual([true, 0]);
  } finally {
    Object.defineProperty(art, "still", { configurable: true, writable: true, enumerable: true, value: still });
  }
});

it("changing board, four times round them all, leaves no listener, timer or picture behind", async () => {
  // by what it is on, its name, which way it hears and its own function: taking off another is not taking it off
  const held = new Map<string, Set<EventListenerOrEventListenerObject>>();
  const at = (on: string, name: string, how?: boolean | EventListenerOptions) => {
    const key = `${on} ${name} ${(typeof how === "object" ? how.capture : how) === true}`;
    return held.get(key) ?? held.set(key, new Set()).get(key)!;
  };
  for (const [name, on] of [["document", document], ["window", window]] as const) {
    const [add, remove] = [on.addEventListener.bind(on), on.removeEventListener.bind(on)];
    vi.spyOn(on, "addEventListener").mockImplementation((type: string, hear: EventListenerOrEventListenerObject, how?: boolean | AddEventListenerOptions) => { at(name, type, how).add(hear); add(type, hear, how); });
    vi.spyOn(on, "removeEventListener").mockImplementation((type: string, hear: EventListenerOrEventListenerObject, how?: boolean | EventListenerOptions) => { at(name, type, how).delete(hear); remove(type, hear, how); });
  }
  const count = () => ({ listeners: Object.fromEntries([...held].map(([key, all]) => [key, all.size])), pictures: host.querySelectorAll("*").length });
  await table(PLAYED[0]);
  const first = count();
  for (let n = 1; n <= 4 * PLAYED.length; n++) await table(PLAYED[n % PLAYED.length]);
  expect(count()).toEqual(first);
  await table(null);
  expect([...held.values()].every((all) => all.size === 0) && host.querySelectorAll(".felt > *").length === 0).toBe(true);
});

describe("what a board loads", () => {
  const HERE = dirname(fileURLToPath(import.meta.url));
  const fileOf = (from: string, asked: string, name = asked.replace(/\?inline$/, "")) => [name, `${name}.ts`, `${name}.tsx`].map((n) => join(dirname(from), n)).find((f) => /\.\w+$/.test(f) && existsSync(f));
  /** `file` and every file it imports outright, by their paths from here; an `import()` is loaded only when it is asked for. */
  function loads(file: string, seen = new Set<string>()): Set<string> {
    if (seen.has(relative(HERE, file))) return seen;
    seen.add(relative(HERE, file));
    if (!/\.tsx?$/.test(file)) return seen;
    for (const [, what, name] of readFileSync(file, "utf8").matchAll(/^(?:import|export)\s+(type\s)?[^;]*?["'](\.[^"']+)["'];/gm)) {
      const next = what ? undefined : fileOf(file, name);
      if (next) loads(next, seen);
    }
    return seen;
  }
  const MODULES = { classic: "classic", parlour: "winter", newyear: "newyear", market: "market", koi: "koi", teahouse: "teahouse", moon: "moon", inkwash: "inkwash" } as const;
  /** The most each board's own files may take, compressed, in kB: its code as written and its pictures.
   *  Classic Felt, which everyone loads, is 9 of its 16 in two tiles, the felt's grain and the nap its lamp picks out.
   *  New Year Courtyard's is mostly its painted tray, 88, and the light across the table, 13 for a phone's and 9 for a larger table's, of which a player loads one.
   *  Night Market is painted: wet ground, glass and light are pictures no drawing of its size could be.
   *  Koi Garden's are mostly painted: the lotus at rest and lit is 44, the net of light on the water 21, the pool 14. */
  const MOST: Record<keyof typeof MODULES, number> = { classic: 16, parlour: 225, newyear: 151, market: 110, koi: 152, teahouse: 95, moon: 100, inkwash: 140 };
  /** What every table with a board loads, whichever it is. */
  const shared = loads(join(HERE, "TableBoard.tsx"));
  const own = (name: string) => [...loads(join(HERE, "art", `${name}.ts`))].filter((f) => !shared.has(f));

  it("the table itself brings no board's art, and no ring", () => {
    const table = [...shared, ...loads(join(HERE, "../components/Table.tsx"))];
    expect(table).toContain("runner.ts");
    expect(table.filter((f) => /^art\//.test(f)).sort()).toEqual(["art/TapMark.tsx", "art/palettes.ts"]);
  });

  it.each(Object.entries(MODULES))("%s brings none of another's", (_, name) => {
    const others = Object.values(MODULES).filter((n) => n !== name).map((n) => `art/${n}.ts`);
    expect([...loads(join(HERE, "art", `${name}.ts`))].filter((f) => others.includes(f))).toEqual([]);
  });

  it("every board with art is weighed here", () => {
    expect(PLAYED.map((b) => b.id).sort()).toEqual(Object.keys(MODULES).sort());
  });

  it.each(Object.entries(MODULES))("%s is no larger than its share", (id, name) => {
    const kb = own(name).reduce((n, f) => n + gzipSync(readFileSync(join(HERE, f))).length, 0) / 1000;
    expect(kb).toBeLessThanOrEqual(MOST[id as keyof typeof MODULES]);
  });
});
