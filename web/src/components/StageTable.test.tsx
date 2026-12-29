// The Collection stage's Close-up · In game switch: the switch is labels only and
// each visit opens on Stage; the Table view mounts the table's own companion layer
// on a fixture seat, so yours stands at the size the table gives the bottom
// seat on the same screen, with no hand, no nameplate and nobody else's; the
// chips play the table's own moves there, and a tap on the felt walks it.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState } from "../auth";
import type { GameState, StatePlayer } from "../protocol";

const { authState } = vi.hoisted(() => ({
  authState: { current: { status: "out", clientId: "cid", user: null } as AuthState },
}));
vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));
const { counts } = vi.hoisted(() => ({ counts: { walks: 0, specials: 0, nudges: 0 } }));
const { ticks } = vi.hoisted(() => ({ ticks: vi.fn() }));
vi.mock("../native", async (importOriginal) => ({ ...await importOriginal<typeof import("../native")>(), haptic: ticks }));
vi.mock("../companion/usage", () => ({
  countWalk: () => { counts.walks += 1; },
  countPoke: (special: boolean) => { if (special) counts.specials += 1; else counts.nudges += 1; },
}));
vi.mock("../auth", async (importOriginal) => {
  const real = await importOriginal<typeof import("../auth")>();
  return { ...real, useAuth: () => authState.current, auth: { updated: () => {}, get state() { return authState.current; } } };
});

import { Stage, ViewSwitch, useStageView } from "./CharacterPage";
import { COMPANIONS, COMPANION_PRODUCTS } from "../companion/look";
import type { Colour } from "../companion/look";
import type { DrawnKind } from "../companion/kinds";
import TableCompanions from "../companion/TableCompanions";
import { HOP_PEAKS, hopFrames } from "../companion/tableMoves";
import { TABLES } from "../companion/seatZones.fixtures";
import type { Rect } from "../companion/seatZones";
import { TABLET_SCREEN } from "../phoneLayout";
import { setLanguageChoice } from "../i18n";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const m = TABLES["phone-land-w2"];
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let spy: ReturnType<typeof vi.spyOn>;
let anims: { box: string; frames: Keyframe[] }[];
let had: unknown;
let tablet = false;
// how far the page is scrolled past the stage: every box drawn that much higher
let scrolled = 0;
const realMatch = window.matchMedia;
const proto = Element.prototype as unknown as { animate?: unknown };

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  try { window.localStorage.clear(); } catch { /* none */ }
  authState.current = { status: "out", clientId: "cid", user: null, collection: true } as AuthState;
  // the real table's felt (a phone's, measured) and the Table view's seat felt
  const rects: Record<string, Rect> = {
    felt: { x: 0, y: 0, ...m.felt }, "pos-left": m.plates.left!, "pos-top": m.plates.top!, "pos-right": m.plates.right!,
    "you-row": m.row!, hand: m.hand, "hand-slot": m.firstCard,
    "char-seat": { x: 0, y: 0, w: 326, h: 180 },
  };
  const viewRects: Record<string, Rect> = { hand: { x: 8, y: 179, w: 310, h: 1 }, "hand-slot": { x: 8, y: 179, w: 1, h: 1 } };
  spy = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const inView = this.closest(".char-seat") !== null;
    const k = Object.keys(rects).find((c) => this.classList.contains(c));
    const r = k ? (inView && viewRects[k] ? viewRects[k] : rects[k]) : { x: 0, y: 0, w: 0, h: 0 };
    const y = r.y - scrolled;
    return { left: r.x, top: y, width: r.w, height: r.h, right: r.x + r.w, bottom: y + r.h, x: r.x, y, toJSON: () => ({}) } as DOMRect;
  });
  vi.useFakeTimers();
  anims = [];
  had = proto.animate;
  proto.animate = function (this: Element, frames: Keyframe[], opts: KeyframeAnimationOptions) {
    let timer = 0;
    const finished = new Promise<void>((r) => { timer = window.setTimeout(r, Number(opts?.duration ?? 0)); });
    anims.push({ box: this.className.toString().split(" ")[0], frames });
    return { finished, cancel: () => window.clearTimeout(timer) };
  };
  tablet = false;
  scrolled = 0;
  counts.walks = 0; counts.specials = 0; counts.nudges = 0;
  window.matchMedia = ((q: string) => ({ matches: q === TABLET_SCREEN ? tablet : false, media: q,
    addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  setLanguageChoice("en");
});
afterEach(() => {
  act(() => root.unmount());
  vi.restoreAllMocks();
  host.remove();
  proto.animate = had;
  window.matchMedia = realMatch;
  spy.mockRestore();
  vi.useRealTimers();
  setLanguageChoice("system");
});

const flush = async (ms = 50) => {
  await act(async () => { vi.advanceTimersByTime(ms); for (let i = 0; i < 6; i++) await Promise.resolve(); });
};
/** The stage as the Collection page draws it: the page holds the view and draws the switch over the stage. */
function Host({ arrives = 0, kind = "bun", colour }: { arrives?: number; kind?: DrawnKind; colour?: Colour }) {
  const [view, setView] = useStageView();
  return (
    <div className="coll-stage-host">
      <ViewSwitch view={view} onView={setView} />
      <div key={kind}><Stage kind={kind} colour={colour ?? (kind === "bun" ? "plain" : "yellow")} size={176} label="Look" moves arrives={arrives} view={view} /></div>
    </div>
  );
}
const stage = async (arrives = 0, kind: DrawnKind = "bun") => {
  await act(async () => { root.render(<Host arrives={arrives} kind={kind} />); });
  await flush();
};
const option = (name: string) => [...host.querySelectorAll<HTMLButtonElement>(".char-view .segmented-btn")].find((b) => b.textContent === name)!;
const chip = (name: string) => [...host.querySelectorAll<HTMLButtonElement>(".char-poses .char-move")].find((b) => b.textContent === name)!;
/** The Hop animations on yours, told by their keyframes (a hop of one of the table's peaks), started by one
 *  press of the Hop chip (and `extra`, run with it). */
const isHop = (frames: Keyframe[]) => HOP_PEAKS.some((k) => JSON.stringify(frames) === JSON.stringify(hopFrames(k)));
async function pressHop(extra?: () => void): Promise<number> {
  const from = anims.length;
  await act(async () => { chip("Hop").click(); extra?.(); });
  await flush(40);
  return anims.slice(from).filter((a) => a.box === "tc-move" && isHop(a.frames)).length;
}
const toTable = async () => { await act(async () => { option("In game").click(); }); await flush(); };

/** The size the real table draws the bottom seat (you) at on this screen. */
async function realTable(): Promise<void> {
  const player = (seat: number): StatePlayer => ({ seat, name: `P${seat}`, is_bot: seat !== 0, look: seat === 0 ? "bun/plain" : null, connected: true,
    team: (seat % 2) as 0 | 1, cards_left: 25, is_banker: false, takeover_in: null, controller: seat === 0 ? "human" : "bot", reserved_for: null, reserved_secs: null });
  const state = { you: 0, room: "R", phase: "play", levels: ["2", "2"], players: [0, 1, 2, 3].map(player), turn: 1, banker: 1,
    trick: { leader: 1, plays: [] }, last_trick: null, round_result: null } as unknown as GameState;
  await act(async () => { root.render(
    <div className="felt">
      <div className="opponent pos-left" /><div className="opponent pos-top" /><div className="opponent pos-right" />
      <div className="you-row" /><div className="hand"><div className="hand-slot" /></div>
      <TableCompanions state={state} />
    </div>); });
  await flush();
}
async function tableSeatSize(): Promise<number> {
  await realTable();
  const px = Number(host.querySelector('.tc-seat[data-seat="0"] .tc-move svg')?.getAttribute("width"));
  await act(async () => { root.render(<></>); });
  return px;
}

describe("the Close-up · In game switch", () => {
  it("reads Close-up · In game, labels only, Close-up by default", async () => {
    await stage();
    const sw = host.querySelector(".char-view")!;
    expect([...sw.querySelectorAll(".segmented-btn")].map((b) => b.textContent)).toEqual(["Close-up", "In game"]);
    expect(sw.textContent).toBe("Close-upIn game");
    expect(option("Close-up").getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".char-stage .char-figures svg.cmp")).not.toBeNull();
    expect(host.querySelector(".table-companions")).toBeNull();
  });

  it("in Chinese it reads 近景 · 牌局中", async () => {
    setLanguageChoice("zh-Hans");
    await stage();
    expect([...host.querySelectorAll(".char-view .segmented-btn")].map((b) => b.textContent)).toEqual(["近景", "牌局中"]);
  });

  it("opens on Close-up on every new visit, even after In game, and clears a choice kept before", async () => {
    window.localStorage.setItem("shengji.collectionView", "table");
    await stage();
    expect(option("Close-up").getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".table-companions")).toBeNull();
    expect(window.localStorage.getItem("shengji.collectionView")).toBeNull();
    await toTable();
    expect(host.querySelector(".table-companions")).not.toBeNull();
    expect(window.localStorage.getItem("shengji.collectionView")).toBeNull();
    act(() => root.unmount());
    root = createRoot(host);
    await stage();
    expect(option("Close-up").getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".table-companions")).toBeNull();
  });

  it("keeps In game across tile taps within the visit", async () => {
    await stage();
    await toTable();
    await stage(1, "chick");
    expect(option("In game").getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".table-companions")).not.toBeNull();
    await stage(2, "bun");
    expect(option("In game").getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".table-companions")).not.toBeNull();
  });

  it("with storage blocked it opens on Close-up and switches as before", async () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    const del = vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("blocked"); });
    try {
      await stage();
      expect(option("Close-up").getAttribute("aria-pressed")).toBe("true");
      await toTable();
      expect(host.querySelector(".table-companions")).not.toBeNull();
      await stage(1, "chick");
      expect(option("In game").getAttribute("aria-pressed")).toBe("true");
    } finally { get.mockRestore(); set.mockRestore(); del.mockRestore(); }
  });
});

it("each move's button and a tap on the figure tick once, in both views, and nothing else does", async () => {
  ticks.mockClear();
  await stage();
  const figure = () => host.querySelector<HTMLElement>(".tc-walk.tc-mine") ?? host.querySelector<HTMLElement>(".coll-figure")!;
  for (const view of ["Close-up", "In game"]) {
    await act(async () => { option(view).click(); });
    await flush();
    expect(ticks).not.toHaveBeenCalled();
    for (const el of [chip("Hop"), chip("Cheer"), chip("Big play"), chip("Steamer pop"), figure()]) {
      await act(async () => { el.click(); });
      expect(ticks.mock.calls).toEqual([["board"]]);
      ticks.mockClear();
      await flush(5000);
    }
  }
});

describe("the In game view", () => {
  it.each([[false, 44], [true, 60]])("draws yours at the bottom seat's size at the table (tablet %s: %i px)", async (tab, px) => {
    tablet = tab;
    const seat = await tableSeatSize();
    expect(seat).toBe(px);
    await stage();
    await toTable();
    const fig = host.querySelector(".char-seat .tc-seat .tc-move svg");
    expect(Number(fig?.getAttribute("width"))).toBe(seat);
  });

  it("is the table's own layer: yours alone, tagged You, in the bottom-left corner, with no cards and no nameplate", async () => {
    await stage();
    await toTable();
    expect(host.querySelectorAll(".char-seat .tc-seat")).toHaveLength(1);
    expect(host.querySelector(".tc-seat")?.getAttribute("data-pos")).toBe("bottom");
    expect(host.querySelector(".tc-you")?.textContent).toBe("You");
    expect(host.querySelector(".char-table .felt")).not.toBeNull();
    expect(host.querySelectorAll(".card, .opponent, .hud, .trick-play")).toHaveLength(0);
    expect(host.querySelector(".char-hand")?.children).toHaveLength(1);
    expect(host.querySelector(".char-hand")?.textContent).toBe("");
    const at = /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(host.querySelector<HTMLElement>(".tc-walk")!.style.transform)!;
    // over the left end of the empty hand line: x by its start, feet clear of a chosen card's lift
    expect(Number(at[1])).toBeLessThan(40);
    expect(Number(at[2])).toBeGreaterThan(80);
  });

  it("keeps the character across a switch and back", async () => {
    await stage();
    await toTable();
    expect(host.querySelector(".tc-move svg.cmp-bun")).not.toBeNull();
    await act(async () => { option("Close-up").click(); });
    await flush();
    expect(host.querySelector(".char-figures svg.cmp-bun")).not.toBeNull();
    expect(host.querySelector(".table-companions")).toBeNull();
  });

  it("Hop, Cheer and Big play play the table's moves on yours; the special's chip is a tap on it", async () => {
    // the idle clock's draws as late as they go: no fidget or walk of its own in the test's window
    vi.spyOn(Math, "random").mockReturnValue(0.999);
    await stage();
    await toTable();
    for (const name of ["Hop", "Cheer", "Big play"]) {
      const from = anims.length;
      await act(async () => { chip(name).click(); });
      await flush(40);
      expect(anims.slice(from).some((a) => a.box === "tc-move"), name).toBe(true);
      await flush(2500);
    }
    // the same chip again plays again, one Hop a press
    expect(await pressHop()).toBe(1);
    expect(await pressHop()).toBe(1);
    await flush(2500);
    await act(async () => { chip("Steamer pop").click(); });
    await flush(40);
    expect(host.querySelector(".tc-move")?.getAttribute("data-move")).toBe("react");
  });

  it("each Hop press plays one Hop, an idle sway just before them counting for none", async () => {
    // the draw that puts the idle fidget (a sway) at 7,688 ms, as the presses below begin
    vi.spyOn(Math, "random").mockReturnValue(0.422);
    await stage();
    await toTable();
    const from = anims.length;
    await flush(7700);
    expect(await pressHop()).toBe(1);
    expect(await pressHop()).toBe(1);
    const moves = anims.slice(from).filter((a) => a.box === "tc-move");
    expect(moves.filter((a) => JSON.stringify(a.frames).includes("rotate(-3deg)"))).toHaveLength(1);
    // the box's every animation counts three: the sway and the two Hops
    expect(moves).toHaveLength(3);
  });

  it("a second Hop for one press is counted as two", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0.999);
    await stage();
    await toTable();
    const box = host.querySelector<HTMLElement>(".char-seat .tc-move")!;
    expect(await pressHop(() => { box.animate(hopFrames(HOP_PEAKS[0]), { duration: 500 }); })).toBe(2);
  });

  it("a tap on the felt walks yours there, as at the table", async () => {
    await stage();
    await toTable();
    const from = anims.length;
    const seat = host.querySelector(".char-seat")!;
    await act(async () => { seat.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 200, clientY: 120 })); });
    await flush(40);
    expect(anims.slice(from).some((a) => a.box === "tc-walk")).toBe(true);
  });

  it("a tile tap seats yours again, so it comes in its own way", async () => {
    await stage();
    await toTable();
    expect(host.querySelectorAll(".tc-seat")).toHaveLength(1);
    await act(async () => { root.render(<Host arrives={1} />); });
    expect(host.querySelectorAll(".tc-seat")).toHaveLength(0);
    await flush(100);
    expect(host.querySelectorAll(".tc-seat")).toHaveLength(1);
  });
});

/** An iPhone's safe areas (the Dynamic Island's status bar, the home indicator), as the table's probe reads them. */
function iPhoneInsets() {
  const real = window.getComputedStyle.bind(window);
  vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) =>
    el.classList.contains("tc-safe-probe")
      ? ({ paddingTop: "59px", paddingBottom: "34px", paddingLeft: "0px", paddingRight: "0px" } as CSSStyleDeclaration)
      : real(el, pseudo));
}
/** Where yours stands on the Table view's felt, or null when it is not drawn. */
const standing = () => {
  const walk = host.querySelector<HTMLElement>(".char-seat .tc-walk.tc-mine");
  const at = walk && /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(walk.style.transform);
  const px = Number(host.querySelector(".char-seat .tc-move svg.cmp")?.getAttribute("width"));
  return at ? { x: Number(at[1]), y: Number(at[2]), px } : null;
};

describe("the Table view inside the scrolling Collection", () => {
  // every companion and colour the Collection sells or gives; the view takes only the look, so an
  // owned and an unowned one draw alike (the browser suite taps both from the page)
  const looks = Object.entries(COMPANIONS).flatMap(([k, cs]) => cs.map((c) => [k, c, k in COMPANION_PRODUCTS ? "sold" : "free"] as const));

  it.each(looks)("draws the %s in %s (%s) on the felt, tapped with the page scrolled under the status bar", async (kind, colour) => {
    iPhoneInsets();
    // the tile tapped far down the page: the stage is 700 px above the screen as the table measures
    scrolled = 700;
    await act(async () => { root.render(<Host kind={kind as DrawnKind} colour={colour} />); });
    await flush();
    await toTable();
    const s = standing();
    expect(s, `${kind}/${colour} not drawn`).not.toBeNull();
    // wholly on the seat's felt (326 x 180)
    expect(s!.x).toBeGreaterThanOrEqual(0);
    expect(s!.y).toBeGreaterThanOrEqual(0);
    expect(s!.x + s!.px).toBeLessThanOrEqual(326);
    expect(s!.y + s!.px).toBeLessThanOrEqual(180);
  });

  it("a tap on the felt walks yours there, then back to its place: a preview keeps no tapped home", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0.999);
    await stage();
    await toTable();
    const home = standing()!;
    const seat = host.querySelector(".char-seat")!;
    await act(async () => { seat.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 290, clientY: 40 })); });
    await flush(1500);
    const away = standing()!;
    expect(Math.hypot(away.x - home.x, away.y - home.y)).toBeGreaterThan(40);
    await flush(6000);
    const back = standing()!;
    expect(Math.hypot(back.x - home.x, back.y - home.y)).toBeLessThan(1);
  });

  it("a moving figure has room past its square, so a special drawn above its head is never cut at its box", async () => {
    await stage();
    await toTable();
    const room = host.querySelector<HTMLElement>(".char-seat .tc-move > .cmp-room")!;
    expect(room.querySelector(":scope > svg.cmp")).not.toBeNull();
    // 25% of the 44 px figure above it, 15% each side, its margins taking it back
    expect(room.style.padding).toBe("11px 7px 3px");
    expect(room.style.margin).toBe("-11px -7px -3px");
    await act(async () => { option("Close-up").click(); });
    await flush();
    const stageRoom = host.querySelector<HTMLElement>(".char-box > .cmp-room")!;
    expect(stageRoom.style.padding).toBe("44px 27px 9px");
  });
});

describe("the view outlives the character", () => {
  it("a new character keeps Table and the same switch, focus on it, with storage blocked", async () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    try {
      await stage();
      const btn = option("In game");
      btn.focus();
      await act(async () => { btn.click(); });
      await flush();
      expect(document.activeElement).toBe(btn);
      await stage(1, "chick");
      expect(option("In game")).toBe(btn);
      expect(btn.isConnected).toBe(true);
      expect(document.activeElement).toBe(btn);
      expect(btn.getAttribute("aria-pressed")).toBe("true");
      await flush(100);
      expect(host.querySelector(".char-seat .tc-move svg.cmp-chick")).not.toBeNull();
    } finally { get.mockRestore(); set.mockRestore(); }
  });
});

describe("telemetry", () => {
  it("a preview's walk, special and nudge count nothing; they still walk and play", async () => {
    await stage();
    await toTable();
    const from = anims.length;
    await act(async () => { host.querySelector(".char-seat")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 200, clientY: 120 })); });
    await flush(40);
    expect(anims.slice(from).some((a) => a.box === "tc-walk")).toBe(true);
    await flush(3500);
    await act(async () => { chip("Steamer pop").click(); });
    await flush(40);
    expect(host.querySelector(".tc-move")?.getAttribute("data-move")).toBe("react");
    // the special ends, and a tap inside its cooldown nudges
    await flush(2000);
    const nudge = anims.length;
    await act(async () => { host.querySelector<HTMLElement>(".tc-walk.tc-mine")!.click(); });
    await flush(40);
    expect(anims.slice(nudge).some((a) => a.box === "tc-move")).toBe(true);
    expect(counts).toEqual({ walks: 0, specials: 0, nudges: 0 });
  });

  it("the real table still counts its walk, special and nudge", async () => {
    await realTable();
    await act(async () => { host.querySelector(".felt")!.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 300, clientY: 150 })); });
    await flush(40);
    expect(counts.walks).toBe(1);
    await flush(3500);
    await act(async () => { host.querySelector<HTMLElement>(".tc-walk.tc-mine")!.click(); });
    // the special ends, and a tap inside its cooldown nudges
    await flush(2000);
    await act(async () => { host.querySelector<HTMLElement>(".tc-walk.tc-mine")!.click(); });
    await flush(40);
    expect(counts).toEqual({ walks: 1, specials: 1, nudges: 1 });
  });
});
