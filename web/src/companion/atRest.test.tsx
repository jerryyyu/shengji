// The companions stand by the nameplates as they are drawn. The table's
// styles centre a nameplate with a `transform`, which is no flight.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState } from "../auth";
import type { GameState } from "../protocol";
import TableCompanions from "./TableCompanions";
import { TABLES } from "./seatZones.fixtures";
import type { Rect } from "./seatZones";

vi.mock("../ws", () => ({ conn: { subscribe: () => () => {}, subscribeStatus: () => () => {}, reconnect: () => {}, send: () => true } }));
vi.mock("../auth", async (original) => ({ ...await original<typeof import("../auth")>(),
  useAuth: () => ({ status: "out", clientId: "cid", user: null, collection: true }) as AuthState }));

const m = TABLES["phone-land-w2"];
const PLATES = { "pos-left": m.plates.left!, "pos-top": m.plates.top!, "pos-right": m.plates.right! };
type Pos = keyof typeof PLATES;
const POS = Object.keys(PLATES) as Pos[];
const posOf = (el: Element) => POS.find((p) => el.classList.contains(p));
const state = {
  you: 0, room: "AB", phase: "play", levels: ["2", "2"], trick: { leader: 1, plays: [] }, last_trick: null, round_result: null,
  players: [0, 1, 2, 3].map((seat) => ({ seat, name: `P${seat}`, is_bot: false, look: "bun/plain", connected: true, team: seat % 2, cards_left: 25 })),
} as unknown as GameState;

/** What the page computes for each nameplate, and how far it is drawn from its place. */
let centred: boolean;
let slid: Record<Pos, [number, number]>;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const real = window.getComputedStyle;

beforeEach(() => {
  centred = false;
  slid = { "pos-left": [0, 0], "pos-top": [0, 0], "pos-right": [0, 0] };
  const rects: Record<string, Rect> = { felt: { x: 0, y: 0, ...m.felt }, "you-row": m.row!, hand: m.hand!, "hand-slot": m.firstCard };
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const pos = posOf(this);
    const r = pos ? { ...PLATES[pos], x: PLATES[pos].x + slid[pos][0], y: PLATES[pos].y + slid[pos][1] }
      : rects[[...this.classList].find((c) => c in rects) ?? ""] ?? { x: 0, y: 0, w: 0, h: 0 };
    return new DOMRect(r.x, r.y, r.w, r.h);
  });
  for (const [name, side] of [["offsetWidth", "w"], ["offsetHeight", "h"]] as const) {
    vi.spyOn(HTMLElement.prototype, name, "get").mockImplementation(function (this: HTMLElement) {
      const pos = posOf(this);
      return pos ? PLATES[pos][side] : 0;
    });
  }
  vi.spyOn(window, "getComputedStyle").mockImplementation((el, pseudo) => {
    const own = real.call(window, el, pseudo);
    const pos = posOf(el);
    if (!pos) return own;
    const { w, h } = PLATES[pos];
    const mine: Record<string, string> = {
      transform: centred ? `matrix(1, 0, 0, 1, ${pos === "pos-top" ? -w / 2 : 0}, ${pos === "pos-top" ? 0 : -h / 2})` : "none",
      translate: slid[pos].some(Boolean) ? slid[pos].map((v) => `${v}px`).join(" ") : "none",
    };
    return new Proxy(own, { get: (t, k) => (typeof k === "string" && k in mine ? mine[k] : Reflect.get(t, k)) });
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

/** Where each seat's companion stands on a table drawn afresh. */
async function spots(): Promise<Record<string, string>> {
  await act(async () => { root.render(null); });
  await act(async () => {
    root.render(
      <div className="felt">
        {POS.map((p) => <div key={p} className={`opponent ${p}`} />)}
        <div className="you-row" /><div className="hand"><div className="hand-slot" /></div>
        <TableCompanions state={state} />
      </div>);
  });
  return Object.fromEntries([...host.querySelectorAll<HTMLElement>(".tc-seat")].map((s) => (
    [s.dataset.pos!, s.querySelector<HTMLElement>(".tc-walk")!.style.transform])));
}

describe("a nameplate's place", () => {
  it("is where it is drawn, however its styles centre it", async () => {
    const plain = await spots();
    expect(Object.keys(plain).sort()).toEqual(["bottom", "left", "right", "top"]);
    centred = true;
    expect(await spots()).toEqual(plain);
    const x = Number(/translate\(([-\d.]+)px/.exec(plain.top)![1]) - (PLATES["pos-top"].x + PLATES["pos-top"].w);
    expect(x >= 0 && x < 44).toBe(true);
  });

  it("is where it will rest while the watch screen slides it there", async () => {
    const plain = await spots();
    centred = true;
    slid = { "pos-left": [300, -80], "pos-top": [-260, 90], "pos-right": [-300, -80] };
    expect(await spots()).toEqual(plain);
  });
});
