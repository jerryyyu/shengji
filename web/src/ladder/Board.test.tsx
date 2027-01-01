/// <reference types="node" />
import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { MESSAGES } from "../i18n/messages";
import Board from "./Board";

const NOW = 1_900_000_000;
const anchor = { id: "h_r56", name: "House R56", rank: 1, rating: 1059, rounds: 200, partners: 6,
  pinned: true, provisional: false, ci95: [1059, 1059], wins: 33, losses: 23, rounds_won: 520, rounds_lost: 480, last_played: NOW - 7200 };
const fresh = { ...anchor, id: "b_000000000001", name: "<Bot>", rating: 1099.8, rank: null,
  pinned: false, provisional: true, ci95: [1010, 1190], wins: 3, losses: 1, rounds_won: 9, rounds_lost: 5, last_played: null, description: "hidden" };
const placed = (name: string, low: number, high: number, rank = 2) =>
  ({ ...anchor, id: `b_${name}`, name, rank, pinned: false, rating: (low + high) / 2, ci95: [low, high] });
const seat = (name: string, i: number) => ({ seat: i, bot_id: `b_${name}`, name });
const game = { id: "g_0000000000000001", seats: ["A", "B", "C", "D"].map(seat), ended_at: 1000, rounds: 5, rated: false, winner_team: 1 };
const live = { id: "g_live", seats: ["A", "B", "C", "B"].map(seat), round: 7, levels: ["8", "10"] };

/** Answers each address with its body, or with a status alone. */
function serve(bodies: Record<string, object | number>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = bodies[url.replace("/api/ladder/", "")] ?? 500;
    return typeof body === "number" ? Response.json({}, { status: body }) : Response.json(body);
  }));
}

let unmount = () => {};
async function show(botId?: string, onSettled?: () => void) {
  const host = document.createElement("div");
  const root = createRoot(host);
  unmount = () => act(() => root.unmount());
  await act(async () => root.render(<Board botId={botId} onSettled={onSettled} />));
  return host;
}

async function board({ bots = [anchor, fresh] as object[], games = [game] as object[], playing = [] as object[], people = 500 as object | number } = {}) {
  serve({ "/api/leaderboard?period=all": people, leaderboard: { bots, fit: { at: 1200 }, benchmark: 1059 }, "games/recent": { games }, "games/live": { games: playing } });
  return show();
}

const page0 = { bot: fresh, standing: null, games: [], benchmark: 1059, rounds: 31, partners: 1, opponents: [], partners_met: [], form: [],
  history: [], thinking: null, placement_target: { rounds: 300, partners: 2 }, placement_needed: { rounds: 269, partners: 1 } };
async function profile(over: object = {}, playing: object[] = []) {
  serve({ [`bots/${fresh.id}`]: { ...page0, ...over }, "games/live": { games: playing } });
  return show(fresh.id);
}

const texts = (host: Element, selector: string) => [...host.querySelectorAll(selector)].map(el => el.textContent);
const press = (host: Element, label: string) => act(async () =>
  [...host.querySelectorAll("button")].find(b => b.textContent?.startsWith(label))?.click());

afterEach(() => { unmount(); unmount = () => {}; vi.useRealTimers(); vi.unstubAllGlobals(); });

it("draws the site's frame around the standings, with Play its one gold button", async () => {
  const host = await board();
  expect([...host.querySelectorAll(".btn.gold")].map(a => [a.getAttribute("href"), a.textContent])).toEqual([["/", "Play"]]);
  expect([...host.querySelectorAll("header .topbar-tab")].map(a => [a.className, a.getAttribute("href"), a.getAttribute("aria-current")]))
    .toEqual([["topbar-tab", "/guides", null], ["topbar-tab", "/rules", null], ["topbar-tab on", "/ladder", "page"]]);
  expect([...host.querySelectorAll("footer a")].map(a => a.getAttribute("href")))
    .toEqual(["/", "/guides", "/rules", "/ladder", "/privacy", "/terms"]);
  expect(texts(host, "h2")).toEqual(["Standings", "Enter your own bot", "Recent replays"]);
  expect(host.querySelector(".build a.btn")?.getAttribute("href")).toBe("/ladder/start");
});

it("keeps the published order, new bots in their own group, and a half-width only on estimates", async () => {
  const host = await board({ bots: [anchor, placed("Close", 1040, 1080), fresh] });
  expect(texts(host, "tbody .name")).toEqual(["House R56The app’s Advanced level · Fixed rating", "Close", "<Bot>"]);
  expect(texts(host, "tbody .rate")).toEqual(["1059", "1060 ± 20", "1100 ± 90"]);
  expect(texts(host, "tbody:last-child .grp-tr")).toEqual(["Not ranked yet · needs 300 rounds and 2 partners"]);
  expect(texts(host, ".lb-rank")).toEqual(["1", "2", "—"]);
  // four games are a record, not a percentage
  expect(texts(host, "tbody .win")).toEqual(["Games won 59% 33–23", "Games won 59% 33–23", "Games won 3–1"]);
  expect(host.querySelector("tbody:last-child a")?.getAttribute("href")).toBe("/ladder/bots/" + fresh.id);
  expect(host.textContent).not.toContain("hidden");
  expect(host.querySelector("bot")).toBeNull();
});

it("places the five best people among the bots, without a rank, and only when five have settled ratings", async () => {
  const player = (rating: number, provisional = false) => ({ name: "Someone", rating, provisional });
  const five = [1030, 1020, 1010, 1000, 990].map(rating => player(rating));
  const bots = [anchor, placed("Under", 990, 1000), fresh];
  const host = await board({ bots, people: { players: [player(1200, true), ...five, player(700)] } });
  expect(texts(host, "tbody:first-of-type .name")).toEqual(["House R56The app’s Advanced level · Fixed rating",
    "Top 5 playersPeople in ranked games · Average rating", "Under"]);
  expect(texts(host, ".people .rate")).toEqual(["~1010"]);
  expect(texts(host, ".lb-rank")).toEqual(["1", "2", "—"]);
  expect(host.textContent).toContain("Player ratings are approximate.");
  expect(host.textContent).not.toContain("Someone");
  unmount();
  for (const people of [500, { players: five.slice(1) }]) {
    const without = await board({ bots, people });
    expect(without.querySelectorAll("tbody:first-of-type tr")).toHaveLength(2);
    expect(without.textContent).not.toContain("Player ratings");
    unmount();
  }
});

it("draws the page without waiting for the people's ratings, and adds their row when they come", async () => {
  let answer = (_: Response) => {};
  let asked: AbortSignal | undefined;
  const hold = () => {
    serve({ leaderboard: { bots: [anchor], fit: null, benchmark: 1059 }, "games/recent": { games: [game] }, "games/live": { games: [live] } });
    const others = fetch;
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      if (!url.startsWith("/api/leaderboard")) return others(url, init);
      asked = init?.signal ?? undefined;
      return new Promise<Response>(resolve => { answer = resolve; });
    }));
    return show();
  };
  const people = () => Response.json({ players: Array.from({ length: 5 }, () => ({ rating: 1010, provisional: false })) });
  const host = await hold();
  expect([host.querySelectorAll("tbody tr").length, host.querySelectorAll(".rp").length, host.querySelectorAll("a.score").length]).toEqual([1, 1, 1]);
  expect(host.querySelector(".people")).toBeNull();
  await act(async () => answer(people()));
  expect(texts(host, ".people .rate")).toEqual(["~1010"]);
  unmount();
  // a page that has gone drops the question, and a late answer
  const gone = await hold();
  unmount();
  expect(asked?.aborted).toBe(true);
  await act(async () => answer(people()));
  expect(gone.querySelector(".people")).toBeNull();
});

it("says who is ahead of House R56 only when a bot's whole range is", async () => {
  const verdict = async (...bots: object[]) => {
    const said = (await board({ bots: [anchor, ...bots] })).querySelector(".sect-head p")?.textContent;
    unmount();
    return said;
  };
  const [ahead, also, close, behind] = [placed("Ahead", 1060, 1100), placed("Also", 1061, 1100), placed("Close", 1059, 1100), placed("Behind", 900, 950)];
  expect(await verdict(close, behind)).toBe("No bot is clearly better than House R56 yet. 1 is too close to call.");
  expect(await verdict(ahead, behind)).toBe("Ahead is better than House R56.");
  expect(await verdict(ahead, also, close)).toBe("Ahead and Also are better than House R56. 1 is too close to call.");
  expect(await verdict(ahead, also, placed("Third", 1070, 1100))).toBe("3 bots are better than House R56.");
  expect(await verdict(fresh)).toBeUndefined();
});

it("lists the games being played first, and marks their bots live", async () => {
  const host = await board({ bots: [anchor, placed("A", 1000, 1100)], playing: [live, { ...live, id: "g_show", exhibition: true }] });
  expect(texts(host, "h2")[0]).toBe("Live now");
  expect([...host.querySelectorAll("a.score")].map(a => a.getAttribute("href"))).toEqual(["/ladder/games/g_live", "/ladder/games/g_show"]);
  expect(texts(host, "a.score")).toEqual(["Watch liveRound 7LevelA & C8B ×210", "Watch liveRound 7LevelA & C8B ×210Exhibition · Not counted"]);
  expect(texts(host, ".scores li:first-child .ahead b")).toEqual(["10"]);
  expect(texts(host, "tbody .last")[1]).toBe("Live");
});

it("writes a replay as a sentence, winners first, and ten before Show more", async () => {
  const games = [game, { ...game, id: "g_2", winner_team: null, rated: true }, ...Array.from({ length: 10 }, (_, i) => ({ ...game, id: `g_x${i}` }))];
  const host = await board({ games });
  expect(texts(host, ".rp .txt").slice(0, 2)).toEqual(["B & D beat A & C", "A & C vs B & D"]);
  expect(texts(host, ".rp small")[0]).toContain("5 rounds · Excluded from ratings");
  expect(host.querySelector(".rp")?.getAttribute("href")).toBe("/ladder/games/" + game.id);
  expect(host.querySelectorAll(".rp")).toHaveLength(10);
  await press(host, "Show more");
  expect(host.querySelectorAll(".rp")).toHaveLength(12);
});

it("says why a game does not count, and how many of its rounds do", async () => {
  const facts = async (over: object) => {
    const said = texts(await board({ games: [{ ...game, ...over }] }), ".rp small")[0];
    unmount();
    return said;
  };
  expect(await facts({ house_fallbacks: 2 })).toContain("Excluded · House bot fallback");
  expect(await facts({ exhibition: true })).toContain("Exhibition · Not counted");
  expect(await facts({ rated: true, rated_rounds: 1 })).toMatch(/Rounds counted: 1$/);
});

it("lists the house bots before any rating update, without a number", async () => {
  const unrated = { ...fresh, id: "h_random", name: "House Random", rating: null, ci95: null, wins: 0, losses: 0, rounds_won: 0, rounds_lost: 0 };
  serve({ leaderboard: { bots: [anchor, unrated], fit: null, benchmark: 1059 }, "games/recent": { games: [] }, "games/live": { games: [] } });
  const host = await show();
  expect([...host.querySelectorAll("tbody:last-child tr:last-child > *")].map(cell => cell.textContent))
    .toEqual(["—", "House RandomPlays a random legal move.", "", "—", "Games won —", "Rounds won —", "—"]);
  expect(host.textContent).not.toContain("Updated");
  expect(host.textContent).toContain("No finished games yet");
});

it("asks again by itself after a failed read, and hides only when the ladder is off", async () => {
  vi.useFakeTimers();
  serve({ leaderboard: 429, "games/recent": { games: [] } });
  const host = await show();
  expect(host.querySelector('[role="status"]')?.textContent).toBe("Couldn’t load the ladder. Trying again…");
  serve({ leaderboard: { bots: [], fit: null, benchmark: 1059 }, "games/recent": { games: [] }, "games/live": 429 });
  await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
  expect(host.textContent).toContain("No ratings yet");
  unmount();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "ladder_disabled" } }, { status: 503 })));
  expect((await show()).textContent).toBe("");
});

it("asks once for a bot that does not exist, and refuses the wrong bot's page", async () => {
  vi.useFakeTimers();
  serve({});
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({}, { status: 404 })));
  const host = await show(fresh.id);
  await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
  expect(host.textContent).toContain("There is no bot at this address.");
  expect(fetch).toHaveBeenCalledTimes(2);
  unmount();
  expect((await profile({ bot: anchor })).querySelector("h1")).toBeNull();
});

it("shows a new bot what it still needs before it is ranked", async () => {
  const host = await profile();
  expect(document.title).toBe("<Bot> · Bot ladder · Sheng Ji");
  expect(host.querySelector("h1 .lb-new")?.textContent).toBe("New");
  expect([...host.querySelectorAll("progress")].map(p => [p.value, p.max])).toEqual([[31, 300], [1, 2]]);
  expect(host.textContent).not.toContain("hidden");
  unmount();
  expect((await profile({ placement_needed: { rounds: 0, partners: 0 } })).querySelector(".strength")?.textContent)
    .toBe("Not ranked yetWaiting for the next rating update.");
});

it("answers first how a ranked bot stands against House R56", async () => {
  const strength = async (standing: object, bot: object = fresh) => {
    const box = (await profile({ standing, bot: { ...bot, id: fresh.id } })).querySelector(".strength");
    const said = [box?.querySelector("h2")?.textContent, box?.querySelector("p")?.textContent, ...texts(box ?? document.body, ".facts > div")];
    unmount();
    return said;
  };
  const facts = ["Rank2", "Rating1080 ± 20", "Games won59% 33–23", "Rounds won52% of 1000"];
  expect(await strength(placed("X", 1060, 1100))).toEqual(["Better than House R56",
    "Its rating is likely between 1060 and 1100. House R56 is 1059.", ...facts]);
  expect((await strength(placed("X", 1050, 1090)))[0]).toBe("Too close to call against House R56");
  expect((await strength(placed("X", 950, 1000)))[0]).toBe("Below House R56");
  serve({ "bots/h_r56": { ...page0, bot: anchor, standing: anchor }, "games/live": { games: [] } });
  const r56 = await show("h_r56");
  expect(texts(r56, ".strength h2")).toEqual(["The bot to beat"]);
  expect(r56.querySelector(".intro .lead")?.textContent).toBe("The app’s Advanced level · Fixed rating");
});

it("tells a bot's own games from its side of the table, above them the one it plays now", async () => {
  const mine = (at: number[]) => game.seats.map((s, i) => at.includes(i) ? { ...s, bot_id: fresh.id, name: "Me" } : s);
  const host = await profile({ games: [
    { ...game, id: "g_1", seats: mine([0]), winner_team: 0 }, { ...game, id: "g_2", seats: mine([3]), winner_team: 0 },
    { ...game, id: "g_3", seats: mine([0]), winner_team: null }, { ...game, id: "g_4", seats: mine([0, 1]) },
  ] }, [live, { ...live, id: "g_mine", seats: mine([2]) }]);
  expect(texts(host, ".rp .res")).toEqual(["Won", "Lost", "—"]);
  expect(texts(host, ".rp .txt")).toEqual(["with C against B & D", "with B against A & C", "with C against B & D", "Me & D beat Me & C"]);
  expect([...host.querySelectorAll("a.score")].map(a => a.getAttribute("href"))).toEqual(["/ladder/games/g_mine"]);
});

it("shows results against opponents and beside partners, sorted as asked", async () => {
  const met = (id: string, wins: number, losses: number, rating: number | null = 1000) =>
    ({ id, name: id, rating, games: wins + losses, wins, losses, rounds: (wins + losses) * 10, rounds_won: wins * 5 });
  const host = await profile({
    opponents: [met("Often", 5, 4), met("h_r56", 4, 4), met("Easy", 6, 0, null), met("Hard", 1, 5), met("Once", 1, 0)],
    partners_met: [met("Mate", 1, 1)] });
  const names = () => texts(host, ".vs tbody .name");
  expect(names()).toEqual(["Often", "h_r56", "Easy", "Hard", "Once"]);
  expect(texts(host, ".vs tbody tr:first-child td")).toEqual(["Rating 1000", "Games won 56% 5–4", "", "Rounds won 28% of 90"]);
  // one game is not enough to be the easiest
  expect(texts(host, ".hl li")).toEqual(["Against House R56h_r5650%Games won 4–4", "Toughest opponentHard17%Games won 1–5", "Easiest opponentEasy100%Games won 6–0"]);
  await press(host, "Games won");
  expect(names()).toEqual(["Easy", "Often", "h_r56", "Hard", "Once"]);
  await press(host, "Partners");
  expect(names()).toEqual(["Mate"]);
  expect(host.querySelector(".sorter")).toBeNull();
  expect(host.querySelector(".hl")).toBeNull();
  // a forfeited game was still a game together, and two rows are enough to sort
  const few = await profile({ opponents: [met("Two", 2, 0), { ...met("Four", 1, 0), games: 4 }] });
  expect(texts(few, ".vs tbody .name")).toEqual(["Four", "Two"]);
  expect(few.querySelector(".sorter select")).not.toBeNull();
});

it("draws games won over time from fifteen games, their marks from five, and the rating from its seventh day", async () => {
  const form = (n: number) => Array.from({ length: n }, (_, i) => ({ id: `g_${i}`, at: i, won: i % 2 === 0, opponents_rating: i ? 1030 : 955 }));
  const history = Array.from({ length: 7 }, (_, i) => ({ at: 86400 * (i + 1), rating: 1000 + 10 * i, rounds: 9, provisional: false }));
  const titles = async (over: object) => {
    const host = await profile(over);
    const said = [texts(host, "h2").filter(h => h !== "Recent replays" && h !== "Not ranked yet"), host.querySelectorAll(".marks i").length, !!host.querySelector(".plot")];
    unmount();
    return said;
  };
  expect(await titles({ form: form(4) })).toEqual([[], 0, false]);
  expect(await titles({ form: form(5) })).toEqual([["Games won and lost"], 5, false]);
  expect(await titles({ form: form(15) })).toEqual([["Games won over time"], 15, true]);
  expect(await titles({ history })).toEqual([["Rating by day"], 0, true]);
  // nothing is said of the strength of a bot without a rating
  const early = await profile({ form: form(5).map(g => ({ ...g, opponents_rating: null })) });
  expect(texts(early, ".split span")).toEqual(["Games vs bots with no rating yet 3–2"]);
  // days apart are drawn apart
  const gap = history.map((day, i) => i === 6 ? { ...day, at: 86400 * 21 } : day);
  const line = (await profile({ history: gap })).querySelector(".rate polyline")?.getAttribute("points")?.split(" ");
  expect(line?.map(p => Number(p.split(",")[0]))).toEqual([0, 5, 10, 15, 20, 25, 100]);
  const host = await profile({ form: form(15), history });
  expect(texts(host, ".split span")).toEqual(["Games vs stronger bots (1000+) 7–7", "Games vs weaker bots (under 1000) 1–0"]);
  expect(host.querySelector(".plot")?.getAttribute("aria-label")).toBe("Games won, average of 10: from 50% to 50%");
  await press(host, "Rating");
  expect(host.querySelector(".plot")?.getAttribute("aria-label")).toBe("1000 → 1060");
});

const page = new DOMParser().parseFromString(readFileSync("ladder.html", "utf8"), "text/html");

it("matches the page a reader gets before the script runs: its frame, heading, lead and links", async () => {
  const host = await board();
  for (const part of ["header", ".intro", ".build", "footer"]) {
    expect(page.querySelector(`#board ${part}`)?.outerHTML, part).toBe(host.querySelector(part)?.outerHTML);
  }
  expect(page.querySelector("#board main")?.className).toBe(host.querySelector("main")?.className);
  expect(page.querySelector(".build a[href='/guides/build-a-sheng-ji-bot']")).not.toBeNull();
  expect(page.title).toBe(MESSAGES["watch.ladderTitle"].en);
});

it("draws the standings the server writes into that page (test_ladder_pages.py reads the same rows)", async () => {
  const { now, bots, rows } = JSON.parse(readFileSync("../server/tests/fixtures/ladder_board_rows.json", "utf8"));
  vi.useFakeTimers({ now: now * 1000 });
  serve({ leaderboard: { bots, fit: null, benchmark: 1059 }, "games/recent": { games: [] }, "games/live": { games: [] } });
  const settled = vi.fn();
  const host = await show(undefined, settled);
  expect([...host.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent))).toEqual(rows);
  expect(settled).toHaveBeenCalledTimes(1);
});
