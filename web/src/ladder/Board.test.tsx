/// <reference types="node" />
import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { MESSAGES } from "../i18n/messages";
import Board from "./Board";

const anchor = { id: "h_r56", name: "House R56", rank: 1, rating: 1059, rounds: 200, partners: 6,
  pinned: true, provisional: false, ci95: [1059, 1059] };
const fresh = { ...anchor, id: "b_000000000001", name: "<Bot>", rating: 1099.8, rank: null,
  pinned: false, provisional: true, ci95: [1010, 1190], description: "hidden" };
const game = { id: "g_0000000000000001", seats: ["A", "B", "C", "D"].map(name => ({ name })),
  ended_at: 1000, rounds: 5, rated: false };

afterEach(() => vi.unstubAllGlobals());

async function draw(status = 200, empty = false, live: object[] = []) {
  const host = document.createElement("div");
  const root = createRoot(host);
  const board = empty ? { bots: [], fit: null } : { bots: [anchor, fresh], fit: { at: 1200 } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("leaderboard")
    ? Response.json(board) : url.endsWith("live") ? Response.json({ games: live })
    : Response.json({ games: empty ? [] : [game] }, { status })));
  await act(async () => root.render(<Board />));
  const result = host.cloneNode(true);
  act(() => root.unmount());
  if (!(result instanceof HTMLElement)) throw new Error("missing board");
  return result;
}

it("keeps the published order and shows a half-width only on estimates", async () => {
  const board = await draw();
  const rows = board.querySelectorAll("tbody tr");
  expect(rows[0].textContent).toContain("House R56");
  expect(rows[0].textContent).not.toContain("±");
  expect(rows[1].textContent).toContain("—<Bot>New");
  expect(rows[1].textContent).toContain("1100 ± 90");
  expect(board.textContent).not.toContain("hidden");
  expect(board.querySelector("caption")).toBeNull();
  expect(board.querySelector("header a")?.getAttribute("href")).toBe("/");
  expect([...board.querySelectorAll("header .btn.gold")].map(a => [a.getAttribute("href"), a.textContent])).toEqual([["/", "Play"]]);
  expect(board.querySelectorAll(".btn.gold")).toHaveLength(1);
  expect([...board.querySelectorAll("header .topbar-tab")].map(a => [a.className, a.getAttribute("href"), a.getAttribute("aria-current")]))
    .toEqual([["topbar-tab", "/guides", null], ["topbar-tab", "/rules", null], ["topbar-tab on", "/ladder", "page"]]);
  expect([...board.querySelectorAll("footer a")].map(a => a.getAttribute("href")))
    .toEqual(["/", "/guides", "/rules", "/ladder", "/privacy", "/terms"]);
  expect(board.querySelector("footer a[href='/privacy']")).not.toBeNull();
  expect(board.querySelector(".lead")?.textContent).toBe("An open ladder for Sheng Ji bots, with public results and replays. "
    + "Clone the code, write one Python method and run it on your computer: how to build a Sheng Ji bot.");
  expect([...board.querySelectorAll(".ladder-head > a")].map(a => [a.className, a.getAttribute("href"), a.textContent]))
    .toEqual([["btn secondary wide", "/ladder/start", "Build a bot"]]);
  expect(board.querySelector("a[href='#recent']")).toBeNull();
  expect(board.querySelector("h1 .tag")?.textContent).toBe("Beta");
  expect(rows[0].querySelector(".lb-rank.top.medal-1")?.textContent).toBe("1");
  expect(board.querySelector("h2#recent")).not.toBeNull();
  expect(rows[1].querySelector(".lb-new")?.textContent).toBe("New");
  expect(board.querySelector("bot")).toBeNull();
  expect(fetch).toHaveBeenCalledWith("/api/ladder/games/recent", expect.anything());
  expect(rows[1].querySelector("a")?.getAttribute("href")).toBe("/ladder/bots/" + fresh.id);
  const replay = board.querySelector("ul a");
  expect(replay?.getAttribute("href")).toBe("/ladder/games/" + game.id);
  expect(replay?.textContent).toContain("A & C vs B & D");
  expect(replay?.textContent).toContain("Excluded from ratings");
});

it("lists the house bots before any rating update: anchors ranked, the rest New without a number", async () => {
  const unrated = { rank: null, rating: null, ci95: null, rounds: 0, partners: 0, pinned: false, provisional: true };
  const bots = [anchor, { ...anchor, id: "h_standard", name: "House Standard", rank: 2, rating: 1000, rounds: 0 },
    { ...unrated, id: "h_heuristic", name: "House Heuristic" }, { ...unrated, id: "h_random", name: "House Random" }];
  const host = document.createElement("div");
  const root = createRoot(host);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("leaderboard")
    ? Response.json({ bots, fit: null }) : Response.json({ games: [] })));
  await act(async () => root.render(<Board />));
  const rows = [...host.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent));
  act(() => root.unmount());
  expect(rows).toEqual([["1", "House R56The app’s Advanced level · Fixed rating", "1059", "6", "200"],
    ["2", "House StandardThe app’s Standard level · Fixed rating", "1000", "6", "0"],
    ["—", "House HeuristicNewA hand-written rules bot.", "—", "0", "0"],
    ["—", "House RandomNewPlays a random legal move.", "—", "0", "0"]]);
  expect(host.textContent).not.toContain("Ratings updated");
});

it("says in one line what each house bot is, and nothing for a remote bot", async () => {
  const lines: Record<string, string> = {
    h_r56: "The app’s Advanced level · Fixed rating", h_standard: "The app’s Standard level · Fixed rating",
    h_heuristic: "A hand-written rules bot.", h_random: "Plays a random legal move.",
  };
  for (const [id, line] of Object.entries(lines)) {
    const host = document.createElement("div");
    const root = createRoot(host);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ bot: { id, name: id }, standing: null, games: [] })));
    await act(async () => root.render(<Board botId={id} />));
    expect(host.querySelector("h1 + p")?.textContent).toBe(line);
    act(() => root.unmount());
  }
  const remote = await profile({ bot: fresh, standing: fresh, games: [] });
  expect(remote.querySelector("h1 + p")).toBeNull();
});

it("distinguishes an empty fit from disabled and unavailable responses", async () => {
  expect((await draw(200, true)).textContent).toContain("No ratings yet");
  expect((await draw(503)).textContent).toContain("Couldn’t load");
  expect((await draw(429)).textContent).toContain("Couldn’t load");
});

async function profile(body: object, status = 200) {
  const host = document.createElement("div");
  const root = createRoot(host);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(body, { status })));
  await act(async () => root.render(<Board botId={fresh.id} />));
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(`/api/ladder/bots/${fresh.id}`, expect.anything());
  const result = host.cloneNode(true);
  act(() => root.unmount());
  if (!(result instanceof HTMLElement)) throw new Error("missing profile");
  return result;
}

it("separates live placement progress from published estimates", async () => {
  const data = { bot: fresh, standing: null, games: [], rounds: 31, partners: 1,
    playing_now: true, placement_target: { rounds: 30, partners: 2 }, placement_needed: { rounds: 0, partners: 1 } };
  const page = await profile(data);
  expect(document.title).toBe("<Bot> · Bot ladder · Sheng Ji");
  expect(page.textContent).toContain("Playing now");
  expect(page.textContent).toContain("30 / 30");
  expect(page.textContent).toContain("New");
  expect(page.textContent).not.toContain("hidden");
  expect(page.querySelectorAll("a[href^='/ladder/games']")).toHaveLength(0);
  expect(page.querySelector("header .topbar-tab.on")?.getAttribute("href")).toBe("/ladder");
  expect(page.querySelector("h1 .tag.live")?.textContent).toBe("Playing now");
  expect(page.querySelector("h1 .tag:not(.live)")).toBeNull();
  expect([...page.querySelectorAll("progress")].map(p => [p.value, p.max])).toEqual([[30, 30], [1, 2]]);
  expect(page.textContent).toContain("1 / 2");
  const live = await profile({ ...data, standing: { ...fresh, rounds: 41 },
    games: [{ ...game, rounds: 26, rated: true, rated_rounds: 1 }] });
  expect(live.querySelector(".summary .me-tile:last-child b")?.textContent).toBe("41");
  expect(live.textContent).toContain("30 / 30");
  expect(live.querySelector("ul a")?.textContent).toContain("Rounds counted: 1");
  const excluded = await profile({ ...data, games: [{ ...game, rated_rounds: 0 }] });
  expect(excluded.querySelector("ul a")?.textContent).toContain("Rounds counted: 0");
  expect(excluded.querySelector("ul .excluded")?.textContent).toBe("Excluded from ratings");
  const fallback = await profile({ ...data, games: [{ ...game, house_fallbacks: 2 }] });
  expect(fallback.querySelector("ul .excluded")?.textContent).toBe("Excluded · House bot fallback");
  const exhibition = await profile({ ...data, games: [{ ...game, exhibition: true }] });
  expect(exhibition.querySelector("ul .excluded")?.textContent).toBe("Exhibition · Not counted");
  const older = await profile({ ...data, placement_target: undefined });
  expect(older.querySelector("progress")).toBeNull();
  const pending = await profile({ ...data, partners: 2, placement_needed: { rounds: 0, partners: 0 } });
  expect(pending.textContent).toContain("Waiting for the next rating update");
  expect(pending.querySelector("progress")).toBeNull();
});

it("links finished replays and presents daily snapshots newest first without inventing missing dates", async () => {
  const data = { bot: fresh, standing: fresh, games: [game] };
  const base = await profile(data);
  expect(base.querySelector("ul a")?.getAttribute("href")).toBe("/ladder/games/" + game.id);
  expect(base.querySelector(".summary .me-tile:last-child b")?.textContent).toBe(String(fresh.rounds));
  expect([...base.querySelectorAll(".summary .me-tile")].map(tile => tile.textContent)).toEqual(["—Rank", "1100Rating ± 90", "200Rounds"]);
  expect(base.textContent).not.toContain("Playing now");
  expect(base.querySelector("progress")).toBeNull();
  const page = await profile({ ...data, history: [
    { at: 1, rating: 923, provisional: true, rounds: 3 },
    { at: 172801, rating: 987, provisional: false, rounds: 31 },
  ] });
  const history = page.querySelectorAll("table.history tbody tr");
  expect(history).toHaveLength(2);
  expect(history[0].textContent).toContain("987");
  expect(history[1].textContent).toContain("923New");
});

it("shows a bot's win rate and whether it won each game", async () => {
  const seats = ["A", "B", "C", "D"].map(name => ({ name, bot_id: name === "A" ? fresh.id : name }));
  const data = { bot: fresh, standing: fresh, record: { wins: 5, losses: 3 }, games: [
    { ...game, id: "g_1", seats, winner_team: 0 }, { ...game, id: "g_2", seats, winner_team: 1 },
    { ...game, id: "g_3", seats, winner_team: null },
    { ...game, id: "g_4", seats: seats.map((s, i) => i === 1 ? { ...s, bot_id: fresh.id } : s), winner_team: 1 },
  ] };
  const page = await profile(data);
  expect(page.querySelector(".me-tiles.four .me-tile:last-child")?.textContent).toBe("63%Win rate · 5–3");
  const rows = [...page.querySelectorAll("ul.grp li")];
  expect(rows.map(row => row.querySelector(".grp-value")?.textContent)).toEqual(["Won", "Lost", "", ""]);
  expect(rows.map(row => row.querySelector(".winner")?.textContent)).toEqual(["A & C", "B & D", undefined, "B & D"]);
  expect(rows.map(row => row.querySelectorAll(".tag").length)).toEqual([0, 0, 0, 1]);
  const idle = await profile({ ...data, record: { wins: 0, losses: 0 } });
  expect(idle.querySelectorAll(".me-tile")).toHaveLength(3);
  const unplaced = await profile({ ...data, standing: null });
  expect([...unplaced.querySelectorAll(".me-tile")].map(tile => tile.textContent)).toEqual(["63%Win rate · 5–3"]);
});

it("hides disabled profiles and refuses the wrong bot", async () => {
  expect((await profile({ error: { code: "ladder_disabled" } }, 503)).textContent).toBe("");
  expect((await profile({}, 503)).textContent).toContain("Couldn’t load");
  expect((await profile({ bot: anchor, games: [] })).querySelector("h1")).toBeNull();
});

const page = new DOMParser().parseFromString(readFileSync("ladder.html", "utf8"), "text/html");

it("matches the page a reader gets before the script runs: its frame, heading, lead and links", async () => {
  const board = await draw();
  for (const part of ["header", ".ladder-head", "footer"]) {
    expect(page.querySelector(`#board ${part}`)?.outerHTML, part).toBe(board.querySelector(part)?.outerHTML);
  }
  expect(page.querySelector("#board main")?.className).toBe(board.querySelector("main")?.className);
  expect(page.querySelector(".lead a[href='/guides/build-a-sheng-ji-bot']")).not.toBeNull();
  expect(page.title).toBe(MESSAGES["watch.ladderTitle"].en);
});

it("draws the standings the server writes into that page (test_ladder_pages.py reads the same rows)", async () => {
  const { bots, rows } = JSON.parse(readFileSync("../server/tests/fixtures/ladder_board_rows.json", "utf8"));
  const host = document.createElement("div");
  const root = createRoot(host);
  const settled = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.endsWith("leaderboard") ? { bots, fit: null } : { games: [] })));
  await act(async () => root.render(<Board onSettled={settled} />));
  expect([...host.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent))).toEqual(rows);
  expect(settled).toHaveBeenCalledTimes(1);
  act(() => root.unmount());
});

it("lists the games being played above the replays, each linked to its page", async () => {
  const seats = ["A", "B", "C", "D"].map((name, seat) => ({ seat, bot_id: name, name }));
  const board = await draw(200, false, [{ id: "g_live", seats, round: 7, levels: ["8", "5"] },
    { id: "g_show", seats, round: 1, levels: ["2", "2"], exhibition: true }]);
  expect([...board.querySelectorAll(".rail h2")].map(h => h.textContent)).toEqual(["Live now", "Recent replays"]);
  const rows = [...board.querySelectorAll(".live-games a")];
  expect(rows.map(a => a.getAttribute("href"))).toEqual(["/ladder/games/g_live", "/ladder/games/g_show"]);
  expect(rows[0].textContent).toBe("A & C vs B & DRound 7 in play · Levels 8–5Live");
  expect(rows[1].textContent).toContain("Exhibition · Not counted");
  expect((await draw()).textContent).not.toContain("Live now");
});

it("links a bot's one live game from its page, and only tags a house bot at several tables", async () => {
  const data = { bot: fresh, standing: null, games: [], playing_now: true };
  expect((await profile({ ...data, live_game: "g_live" })).querySelector("h1 a.tag.live")?.getAttribute("href"))
    .toBe("/ladder/games/g_live");
  const house = await profile({ ...data, live_game: null });
  expect(house.querySelector("h1 a")).toBeNull();
  expect(house.querySelector("h1 .tag.live")?.textContent).toBe("Playing now");
});

it("shows results against opponents and beside partners, sorted as asked", async () => {
  const met = (id: string, games: number, wins: number, losses: number) =>
    ({ id, name: id, rating: id === "Easy" ? null : 1000, games, wins, losses, rounds: games * 10, rounds_won: wins * 10 });
  const body = { bot: fresh, standing: fresh, games: [],
    opponents: [met("Often", 9, 5, 4), met("Easy", 4, 4, 0), met("Hard", 3, 0, 3), met("Once", 1, 1, 0)],
    partners_met: [met("Mate", 2, 1, 1)] };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(body)));
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<Board botId={fresh.id} />));
  const names = () => [...host.querySelectorAll(".versus-table tbody th")].map(cell => cell.textContent);
  const press = (label: string) => act(async () =>
    [...host.querySelectorAll<HTMLButtonElement>(".versus button")].find(b => b.textContent?.startsWith(label))?.click());
  const picks = () => [...host.querySelectorAll(".versus-picks > div")].map(pick => pick.textContent);
  expect(names()).toEqual(["Often", "Easy", "Hard", "Once"]);
  // one game is not enough to be the favorite
  expect(picks()).toEqual(["Most playedOften9 games · 5–4", "Favorite opponentEasy4 games · 4–0", "Toughest opponentHard3 games · 0–3"]);
  await press("Won–lost");
  expect(names()).toEqual(["Easy", "Once", "Often", "Hard"]);
  await press("Won–lost");
  expect(names()[0]).toBe("Hard");
  await press("Partners");
  expect(names()).toEqual(["Mate"]);
  expect(picks()).toEqual(["Most playedMate2 games · 1–1"]);
  act(() => root.unmount());
});
