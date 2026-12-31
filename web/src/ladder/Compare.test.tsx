import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Board from "./Board";
import { perMove } from "./data";

const standing = (id: string, name: string, over = {}) => ({ id, name, rank: 3, rating: 1070, provisional: false, pinned: false,
  rounds: 400, partners: 5, ci95: [1050, 1090], wins: 12, losses: 8, rounds_won: 220, rounds_lost: 180, last_played: 1000, ...over });
const met = (id: string, name: string, wins: number, losses: number) =>
  ({ id, name, rating: 1000, games: wins + losses, wins, losses, rounds: 50, rounds_won: 30 });
const bot = (id: string, name: string, over = {}) => ({ bot: { id, name }, standing: standing(id, name), benchmark: 1059, games: [],
  rounds: 400, partners: 5, opponents: [], partners_met: [], form: [], history: [], thinking: null,
  placement_target: { rounds: 100, partners: 2 }, placement_needed: { rounds: 0, partners: 0 }, ...over });
const meeting = (n: number, won: boolean, partner: string) => ({ id: `g_${n}`, at: 1_800_000_000 + n, won, partner });

let root: Root;
let host: HTMLElement;
beforeEach(() => { host = document.createElement("div"); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); vi.unstubAllGlobals(); });
const texts = (selector: string) => [...host.querySelectorAll(selector)].map(el => el.textContent);
async function show(bots: Record<string, object>, versus?: string) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = bots[url.replace("/api/ladder/bots/", "")];
    return body ? Response.json(body) : Response.json({}, { status: 404 });
  }));
  await act(async () => root.render(<Board botId="b_a" versus={versus} />));
}
const ann = bot("b_a", "Ann", {
  opponents: [met("h_r56", "House R56", 6, 4), met("b_b", "Bob", 2, 1)], partners_met: [met("b_c", "Cat", 5, 5)],
  thinking: { mean_ms: 312, plays: 900 },
});
const bob = bot("b_b", "Bob", { standing: standing("b_b", "Bob", { provisional: true, rating: null, ci95: null, wins: 1, losses: 2 }) });

it("sets two bots side by side, then the games where they met, newest first", async () => {
  await show({ "b_a?vs=b_b": { ...ann, meetings: [meeting(3, false, "Cat"), meeting(1, true, "Bob")] }, b_b: bob }, "b_b");
  expect(texts(".cmp thead a")).toEqual(["Ann", "Bob"]);
  expect([...host.querySelectorAll(".cmp tbody tr")].map(row => [...row.children].map(cell => cell.textContent))).toEqual([
    ["Rank", "3", "—"], ["Rating", "1070 ± 20", "—"], ["Games won", "60% 12–8", "1–2"], ["Rounds won", "55%", "55%"],
    ["Against House R56", "60% 6–4", "—"], ["Time per move", "0.31 s", "—"]]);
  expect(texts(".met dd")).toEqual(["2–1", "—"]);
  expect([...host.querySelectorAll("a.rp")].map(a => [a.getAttribute("href"), a.querySelector(".res")?.textContent]))
    .toEqual([["/ladder/games/g_3", "Lost"], ["/ladder/games/g_1", "Won"]]);
  expect(texts("a.rp bdi")).toEqual(["Cat", "Bob"]);
  expect(document.title).toBe("Ann vs Bob · Bot ladder · Sheng Ji");
});

it("keeps the two side by side when the server sends no time and no meetings", async () => {
  const { thinking: _, ...older } = ann;
  await show({ "b_a?vs=b_b": older, b_b: bob }, "b_b");
  expect(texts(".cmp thead a")).toEqual(["Ann", "Bob"]);
  expect(texts(".cmp tbody tr:last-child > *")).toEqual(["Time per move", "—", "—"]);
  expect(texts("a.rp")).toEqual([]);
});

it("shows an unrated bot's time per move", async () => {
  await show({ b_a: { ...bob, bot: { id: "b_a", name: "Ann" }, thinking: { mean_ms: 312, plays: 40 } } });
  expect(texts(".facts > div")).toEqual(["Time per move0.31 s"]);
});

it("offers every bot it has met, by name, and says when there is no such bot", async () => {
  await show({ b_a: ann });
  expect(texts(".compare option")).toEqual(["—", "Bob", "Cat", "House R56"]);
  expect(texts(".facts dt").at(-1)).toBe("Time per move");
  act(() => root.unmount());
  root = createRoot(host);
  await show({ "b_a?vs=b_gone": ann }, "b_gone");
  expect(host.textContent).toContain("There is no bot at this address.");
});

it("gives a time to two figures", () => {
  expect([44, 312, 1530, 12_400].map(mean_ms => perMove({ mean_ms, plays: 1 }))).toEqual(["0.04 s", "0.31 s", "1.5 s", "12 s"]);
  expect(perMove(null)).toBeNull();
});
