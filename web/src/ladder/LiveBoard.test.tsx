import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import fixture from "../replay/server-round-finished.fixture.json";
import type { LiveGame } from "./data";
import { ALL_HANDS } from "../watch/playback";
import LiveBoard, { RESULT_MS } from "./LiveBoard";
import { linesOf, pairUp, readRound, tricksOf, watchable } from "./liveRound";

const names = ["Mei", "Li", "Alice", "Lin"];
const game = (id: string, round: number, over: Partial<LiveGame> = {}): LiveGame =>
  ({ id, round, levels: ["3", "K"], seats: names.map((name, seat) => ({ seat, bot_id: `b_${seat}`, name })), ...over });
const doc = (table: string, round: number, last = false) =>
  ({ table, round, last, seat: 0, players: names, finished: true, events: fixture.events });

const asked: string[] = [];
/** Rounds the server has, by "game/round"; every other one is a 404. */
let rounds: Record<string, object> = {};
/** How many rounds a game that has ended finished. */
let played: Record<string, number> = {};
let host: HTMLElement;
let root: Root;
beforeEach(() => {
  vi.useFakeTimers();
  asked.length = 0;
  rounds = { "g_a/6": doc("g_a", 6) };
  played = {};
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const [id, round] = [url.split("/")[4], url.split("/")[6]];
    asked.push(`${id}/${round}`);
    if (!round) return Response.json({ rounds: Array.from({ length: played[id] ?? 0 }) });
    const body = rounds[`${id}/${round}`];
    return body ? Response.json(body) : Response.json({}, { status: 404 });
  }));
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); vi.useRealTimers(); vi.unstubAllGlobals(); });

const show = (...games: LiveGame[]) => act(async () => root.render(<LiveBoard games={games} />));
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const press = (label: string) => act(async () => host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)?.click());
const slider = () => host.querySelector<HTMLInputElement>("input[type=range]");
const at = () => Number(slider()?.value);
const drag = (to: number) => act(async () => {
  const input = slider();
  if (!input) throw new Error("no timeline");
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, String(to));
  input.dispatchEvent(new Event("input", { bubbles: true }));
});
const texts = (selector: string) => [...host.querySelectorAll(selector)].map(el => el.textContent);
const load = async () => {
  const shown = await readRound("g_a", 6, new AbortController().signal);
  if (!shown) throw new Error("no round");
  return shown;
};

it("plays the newest finished round by itself, never the one in play", async () => {
  await show(game("g_a", 7), game("g_b", 3));
  expect(asked).toEqual(["g_a/6"]);
  expect(texts(".sect-head a")).toEqual(["Round 6"]);
  expect(at()).toBe(0);
  await wait(ALL_HANDS.lift + ALL_HANDS.play);
  expect(at()).toBe(1);
  await press("Pause");
  await wait(10_000);
  expect(at()).toBe(1);
  // the game on the table is not repeated among the others
  expect([...host.querySelectorAll("a.score")].map(a => a.getAttribute("href"))).toEqual(["/ladder/games/g_b"]);
});

it("shows every hand by suit, down to none, and points that end at the round's own", async () => {
  await show(game("g_a", 7));
  const counts = () => texts(".lt-hands p > span:last-child").map(Number);
  const start = counts();
  expect(new Set(start).size).toBe(1);
  await press("Next trick");
  const shown = await load();
  const second = tricksOf(shown)[1].from;
  expect(at()).toBe(second);
  expect(counts()).toEqual([0, 1, 2, 3].map(seat => shown.frames[second].hands[seat]?.length));
  await drag(shown.frames.length - 1);
  expect(counts()).toEqual([0, 0, 0, 0]);
  expect(texts(".lt-points strong")).toEqual([`${shown.frames.at(-1)?.result?.attacker_points} / 80`]);
  expect(host.querySelector(".lt-over")?.textContent).toContain("Won");
});

it("lists each trick with its winner, and goes to the one chosen", async () => {
  await show(game("g_a", 7));
  const tricks = tricksOf(await load());
  expect(host.querySelectorAll(".lt-tricks li")).toHaveLength(tricks.length);
  await act(async () => host.querySelector<HTMLButtonElement>(".lt-tricks li:nth-child(3) button")?.click());
  expect(at()).toBe(tricks[2].from);
  expect(texts(".lt-tricks [aria-current] .no")).toEqual(["3"]);
  await press("Previous trick");
  expect(at()).toBe(tricks[1].from);
});

it("copies a link that opens the replay at this trick", async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  await show(game("g_a", 7));
  await press("Next trick");
  await act(async () => [...host.querySelectorAll("button")].find(b => b.textContent === "Share")?.click());
  expect(writeText).toHaveBeenCalledWith(`${location.origin}/ladder/games/g_a/6#t2`);
  expect(texts(".lt-controls button").at(-1)).toBe("Copied");
});

it("goes on to the game's next finished round, then its last one, then another game", async () => {
  rounds["g_a/8"] = doc("g_a", 8);
  rounds["g_a/9"] = doc("g_a", 9);
  rounds["g_a/10"] = doc("g_a", 10, true);
  rounds["g_b/2"] = doc("g_b", 2);
  const label = () => texts(".sect-head a")[0];
  const end = async () => { await drag(Number(slider()?.max)); await wait(RESULT_MS); };
  await show(game("g_a", 7), game("g_b", 3));
  await end();
  // round 7 is still being played, so the result stays
  expect([label(), asked.length]).toEqual(["Round 6", 1]);
  await show(game("g_a", 9), game("g_b", 3));
  await wait(RESULT_MS);
  expect([label(), at()]).toEqual(["Round 8", 0]);
  // the game ended two rounds on: its last round is still owed, not the one between
  played["g_a"] = 10;
  await show(game("g_b", 3));
  await end();
  expect(label()).toBe("Round 10");
  await end();
  expect([label(), asked.at(-1)]).toEqual(["Round 2", "g_b/2"]);
});

it("stays on a paused round, and starts paused where motion is reduced", async () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  rounds["g_a/7"] = doc("g_a", 7);
  await show(game("g_a", 7));
  await wait(5000);
  expect(at()).toBe(0);
  await drag(Number(slider()?.max));
  await show(game("g_a", 8));
  await wait(RESULT_MS * 2);
  expect(texts(".sect-head a")).toEqual(["Round 6"]);
});

it("plays another game when the first one's round cannot be read", async () => {
  rounds = { "g_b/2": doc("g_b", 2) };
  await show(game("g_a", 7), game("g_b", 3));
  expect(asked).toEqual(["g_a/6", "g_b/2"]);
  expect(host.querySelector(".sect-head a")?.getAttribute("href")).toBe("/ladder/games/g_b");
});

it("leaves the scoreboards where no round can be read", async () => {
  rounds = {};
  await show(game("g_a", 7));
  expect(texts("a.score")).toHaveLength(1);
  expect(texts("h2")).toEqual(["Live now"]);
  expect(host.querySelector(".lt-felt")).toBeNull();
  await show();
  expect(host.textContent).toBe("");
});

it("picks a game with a finished round, a ranked one first", () => {
  expect(watchable([game("g_new", 1), game("g_show", 4, { exhibition: true }), game("g_ranked", 2)]).map(({ id }) => id))
    .toEqual(["g_ranked", "g_show"]);
});

it("puts trumps first in a hand, keeps an empty suit, and tiles pairs", async () => {
  const { replay } = await load();
  const { trumpSuit, trumpRank } = replay.setup;
  const lines = linesOf(["BJ", `S${trumpRank}`, "SA", "HA", "CA", "DA"], replay);
  expect(lines.map(line => line.suit)).toEqual(["T", ...["S", "H", "C", "D"].filter(suit => suit !== trumpSuit)]);
  expect(lines[0].cards[0]).toBe("BJ");
  expect(lines[0].cards).toContain(`S${trumpRank}`);
  expect(linesOf([], replay).every(line => line.cards.length === 0)).toBe(true);
  expect(pairUp(["SA", "SA", "SK", "SQ", "SQ"])).toEqual([["SA", "SA"], ["SK"], ["SQ", "SQ"]]);
});
