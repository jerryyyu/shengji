// Who hears a board: only the player's own tap, at their own table or in the
// Collection, with the server's word and Sound on; and when its file is asked for.
import { act } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setMuted } from "../../audio";
import { auth } from "../../auth";
import type { GameState } from "../../protocol";
import { BoardStage } from "../BoardStage";
import TableBoard from "../TableBoard";
import { parseBoard } from "../registry";
import { useBoardSounds } from "./access";
import * as player from "./player";

vi.mock("./player", () => ({ playSound: vi.fn(), loadSounds: vi.fn(() => Promise.resolve(null)), hushSounds: vi.fn() }));
vi.mock("../../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const account = (sounds: boolean) => ({ name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann",
  features: { collection: true, boards: true, ...(sounds ? { sounds } : {}) }, board: "koi" });
const PLAYERS = [0, 1, 2, 3].map((seat) => ({ seat, name: `P${seat}`, is_bot: seat % 2 === 1, team: seat % 2 }));
const game = (over: object = {}) => ({ room: "AB", you: 0, phase: "play", turn: 1, banker: 1, passed: [], players: PLAYERS,
  last_trick: null, tricks_done: 3, round_result: null, ...over }) as unknown as GameState;
const KOI = parseBoard("koi");
/** Where the koi and the willow stand; the felt is a phone's. */
const RECTS: Record<string, readonly [number, number, number, number]> = { R: [715, 46, 52, 52], E: [577, 7, 44, 76] };
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
/** The boards' files asked for; the page's own is fetched beside them. */
const files = () => vi.mocked(player.loadSounds).mock.calls.filter(([set]) => set !== "app");
const played = () => vi.mocked(player.playSound).mock.calls;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  setMuted(false);
  auth.signedIn(account(true));
  Element.prototype.animate = () => ({ cancel: () => {} }) as unknown as Animation;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const slot = this.matches(".board-slot") ? this.getAttribute("data-slot") : null;
    if (this.matches(".felt")) return new DOMRect(0, 0, 844, 390);
    return slot ? new DOMRect(...RECTS[slot]) : new DOMRect(-9999, -9999, 0, 0);
  });
  for (const [name, v] of [["offsetWidth", 844], ["offsetHeight", 390], ["clientWidth", 844]] as const) vi.spyOn(HTMLElement.prototype, name, "get").mockReturnValue(v);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Reflect.deleteProperty(Element.prototype, "animate");
});

/** The page round it, which lets the boards be heard. */
const Page = ({ children }: { children: ReactNode }) => { useBoardSounds(); return children; };
const show = (what: ReactNode) => act(async () => { root.render(<Page>{what}</Page>); });
async function table(state = game(), watching = false): Promise<void> {
  await show(<div className="table-screen"><div className="felt"><TableBoard board={KOI} state={state} watching={watching} /></div></div>);
  await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
}
const tap = (slot: string, on = ".felt") => {
  const [x, y, w, h] = RECTS[slot];
  act(() => { for (const type of ["pointerdown", "click"]) host.querySelector(on)!.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail: 1, clientX: x + w / 2, clientY: y + h / 2 })); });
};

describe("at the table", () => {
  it("your tap sounds the act it starts, and nothing that act sets off", async () => {
    await table();
    vi.useFakeTimers();
    tap("R");
    act(() => { vi.advanceTimersByTime(10_000); });
    tap("E");
    act(() => { vi.advanceTimersByTime(10_000); });
    expect(played().map(([, when]) => when)).toEqual(["R/lap", expect.stringMatching(/^E\/(pull|light|douse)$/)]);
  });

  it("a tap too soon to play makes none", async () => {
    await table();
    for (let n = 0; n < 5; n++) tap("R");
    expect(played()).toHaveLength(1);
  });

  it("a deal, a big trick and the cards make none; a round won asks for its own, which no board has yet", async () => {
    await table();
    await table(game({ tricks_done: 4, last_trick: { winner: 2, points: 25, leader: 0, plays: [] } }));
    await table(game({ phase: "deal", turn: null }));
    expect(played()).toEqual([]);
    await table(game({ phase: "round_end", round_result: { winner_team: 0 } }));
    await table(game({ phase: "deal", turn: null }));
    expect(played()).toEqual([["koi", "won"]]);
  });

  it("watching makes none and asks for no file", async () => {
    await table(game(), true);
    vi.useFakeTimers();
    tap("R");
    await act(async () => { vi.advanceTimersByTime(20_000); });
    expect([played(), vi.mocked(player.loadSounds).mock.calls]).toEqual([[], []]);
  });

  it("asks for its board's file once the table has settled, and lets go of it when it is left", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await table();
    expect(files()).toEqual([]);
    await act(async () => { vi.advanceTimersByTime(20_000); });
    expect(files()).toEqual([["koi"]]);
    await show(null);
    expect(player.hushSounds).toHaveBeenCalled();
  });

  it.each([["Sound is off", () => { setMuted(true); }], ["the switch is off", () => { auth.signedIn(account(false)); }]])("asks for nothing while %s", async (_, off) => {
    off();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await table();
    await act(async () => { vi.advanceTimersByTime(20_000); });
    expect(files()).toEqual([]);
  });

  it("asks for it when Sound is turned on there", async () => {
    setMuted(true);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await table();
    act(() => { setMuted(false); });
    await act(async () => { vi.advanceTimersByTime(20_000); });
    expect(files()).toEqual([["koi"]]);
  });

  it("with the switch off a tap plays the toy and no sound", async () => {
    auth.signedIn(account(false));
    await table();
    tap("R");
    expect([played(), localStorage.getItem("shengji.boardSounds")]).toEqual([[], "off"]);
  });
});

describe("with the switch on for everyone", () => {
  // no account's own feature, and no board bought: the server's word for everyone is enough
  const EVERYONE = { clientId: "cid", collection: true, boards: true, sounds: true } as const;
  it.each([["a guest", { ...EVERYONE, status: "out", user: null }], ["a player signed in", { ...EVERYONE, status: "in", user: account(false) }],
    ["a player whose account could not be read", { ...EVERYONE, status: "out", user: null, accountUnread: true }]] as const)("%s hears a table and the Collection, a table not owned too, in both views", async (_, state) => {
    auth.state = state;
    await table();
    tap("R");
    expect(played()).toEqual([["koi", "R/lap"]]);
    await show(null);
    for (const view of ["inGame", "closeUp"] as const) {
      vi.mocked(player.playSound).mockClear();
      await show(<BoardStage board={KOI} view={view} />);
      await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
      act(() => { host.querySelector<HTMLElement>('[data-taps="R"]')!.click(); });
      expect([view, played()]).toEqual([view, [["koi", "R/lap"]]]);
      await show(null);
    }
  });
});

it("in the Collection a tap sounds, and its file is asked for as the finger first comes down on a toy", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  await show(<BoardStage board={KOI} view="inGame" />);
  await vi.waitFor(() => expect(host.querySelectorAll(".board-slot")).toHaveLength(2));
  await act(async () => { vi.advanceTimersByTime(20_000); });
  expect(files()).toEqual([]);
  tap("R");
  expect(files()).toEqual([["koi"]]);
  expect(played()).toEqual([["koi", "R/lap"]]);
});
