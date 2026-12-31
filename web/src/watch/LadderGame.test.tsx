import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import fixture from "../replay/server-round-finished.fixture.json";
import LadderGame from "./LadderGame";
import { CARD_HOLD_MS, FOLLOW_MS } from "./WatchScreen";
const joined: string[] = [];
vi.mock("../audio", () => ({ prewarmAudio: () => {}, isMuted: () => true, setMuted: () => {},
  subscribeMuted: () => () => {}, play: () => {}, resetAnnouncer: () => {}, announceState: () => {} }));
vi.mock("../queue/store", () => ({ queue: { setPlayMode: () => {}, join: () => { joined.push("queue"); } } }));
vi.mock("../codeJoin", () => ({ codes: { open: (code: string) => { joined.push(code); return true; } } }));
vi.mock("../roundTelemetry", () => ({ rounds: { noteEntry: () => {} } }));
vi.mock("../ws", () => ({ conn: { send: () => true, subscribe: () => () => {}, subscribeStatus: () => () => {},
  status: "open", generation: 1, chatHistory: () => [] } }));

const banker = fixture.events.find((e) => e.e === "trump")?.banker;
const feed = {
  table: "abc123", watcher: "w".repeat(32), mode: "casual", live_round: 4, code: "CSUL",
  rerun: false, waiting: false, round: 3, seat: banker, players: ["Mei", "Li", "Alice", "Lin"],
  finished: true, events: fixture.events,
};
const urls: string[] = [];
const beacons: string[] = [];
let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  // jsdom has no modal top layer: the round end's dialog only needs to open
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true,
    value: function (this: HTMLDialogElement) { this.setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true,
    value: function (this: HTMLDialogElement) { this.removeAttribute("open"); } });
  urls.length = 0;
  beacons.length = 0;
  sessionStorage.clear();
  Object.defineProperty(navigator, "sendBeacon", { configurable: true,
    value: (url: string) => { beacons.push(url); return true; } });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const tabs = () => [...host.querySelectorAll<HTMLButtonElement>("[role=tab]")];
describe("ladder replay", () => {
  const game = "g_0123456789abcdef";
  const path = `/ladder/games/${game}`;
  const canonical = document.createElement("link");
  canonical.rel = "canonical";
  beforeEach(() => document.head.appendChild(canonical));
  afterEach(() => { canonical.remove(); history.replaceState(null, "", "/"); });

  it("sums up a finished game, each moment opening its replay there", async () => {
    const seats = [[90, 1065], [50, 530], [76, 855], [40, 460]].map(([tricks, points]) => ({ tricks, points }));
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      players: feed.players, levels: ["A", "4"], winner_team: 0, forfeited: [],
      rounds: [{ round: 1, winner_team: 0, level_change: 2, banker: 0, trump: "H", trump_rank: "2" }],
      summary: { seats, moments: [{ kind: "gain", round: 1, team: 0, levels: 2 },
        { kind: "trick", round: 1, trick: 13, seat: 1, points: 55 }, { kind: "close", round: 1, team: 0, points: 75 }] },
    })));
    await act(async () => root.render(<LadderGame game={game} initial={0} />));
    expect([...host.querySelectorAll(".moments a")].map(a => [a.getAttribute("href"), ...[...a.children].map(c => c.textContent)])).toEqual([
      [`${path}/1`, "Most levels gained · Round 1", "Mei & Alice", "+2"],
      [`${path}/1#t13`, "Biggest trick · Round 1 · Trick 13", "Li", "+55"],
      [`${path}/1`, "Closest round · Round 1", "Mei & Alice", "75 / 80"]]);
    expect([...host.querySelectorAll(".by-player tbody tr")].map(row => [...row.children].map(c => c.textContent)))
      .toEqual([["Mei", "90", "1065"], ["Alice", "76", "855"], ["Li", "50", "530"], ["Lin", "40", "460"]]);
  });

  it("opens a shared link's round at its trick", async () => {
    history.replaceState(null, "", `${path}/3#t2`);
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...feed, table: game, rerun: true })));
    await act(async () => root.render(<LadderGame game={game} initial={3} />));
    // the first trick's 20 points are already the attackers'
    expect(host.textContent).toContain("20/80");
  });

  it("lists the newest round first, each linked and with its winning partnership", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      players: feed.players, levels: ["2", "4"], winner_team: 1, forfeited: [], rounds: [
        { round: 1, winner_team: 1, level_change: 2, banker: 0, trump: "H", trump_rank: "2" },
        { round: 2, winner_team: 0, level_change: 0, banker: 3, trump: "NT", trump_rank: "5" },
      ],
    })));
    await act(async () => root.render(<LadderGame game={game} initial={0} />));
    const link = host.querySelector("ol li:last-child a");
    expect([...host.querySelectorAll("ol a")].map(a => a.getAttribute("href"))).toEqual([`${path}/2`, `${path}/1`]);
    expect(document.title).toBe("Mei & Alice vs Li & Lin · Replay · Sheng Ji");
    expect(canonical.href).toBe(`https://playshengji.com${path}`);
    const results = (n: number) => [...host.querySelectorAll(`li:nth-child(${n}) .result`)].map(r => [r.textContent, r.className]);
    expect(results(2)).toEqual([["Mei & Alice Lost", "result"], ["Li & Lin Won +2", "result won"]]);
    expect(results(1)).toEqual([["Mei & Alice Won", "result won"], ["Li & Lin Lost", "result"]]);
    expect(host.querySelector("h1")?.textContent).toBe("Mei & AliceLevel 2 · Rounds won: 1vsLi & Lin WonLevel 4 · Rounds won: 1");
    expect(link?.textContent).toContain("Trump ♥ 2 · Banker Mei");
    expect(host.querySelector("ol li:first-child small")?.textContent).toContain("Banker Lin");
  });

  it("names who forfeited and marks no winner, keeping the rounds' results", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      players: feed.players, levels: ["2", "4"], winner_team: null, forfeited: ["Lin"], rounds: [
        { round: 1, winner_team: 1, level_change: 2, banker: 0, trump: "H", trump_rank: "2" },
      ],
    })));
    await act(async () => root.render(<LadderGame game={game} initial={0} />));
    expect(host.querySelector(".ladder-note")?.textContent).toBe("Lin forfeited");
    expect(host.querySelector("h1 .tag")).toBeNull();
    expect(host.querySelector("li .result.won")?.textContent).toBe("Li & Lin Won +2");
  });

  it.each([0, 1])("keeps navigation on a temporary outage at round %i", async initial => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("service unavailable", { status: 503 })));
    await act(async () => root.render(<LadderGame game={game} initial={initial} />));
    expect(host.querySelector('[role="status"]')?.textContent).toContain("Couldn't open");
    expect(host.querySelector('a[href="/ladder"]')).not.toBeNull();
  });

  it("hides the page if the ladder was disabled", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "ladder_disabled" } }, { status: 503 })));
    await act(async () => root.render(<LadderGame game={game} initial={0} />));
    expect(host.textContent).toBe("");
  });

  it.each([
    { table: "g_ffffffffffffffff" },
    { round: 2 },
    { finished: false },
    { rerun: false },
    { events: fixture.events.filter(e => e.e !== "round_end") },
  ])("refuses a mismatched or incomplete round %#", async (override) => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      ...feed, table: game, round: 1, rerun: true, ...override,
    })));
    await act(async () => root.render(<LadderGame game={game} initial={1} />));
    expect(tabs()).toHaveLength(0);
    expect(host.querySelector(".ladder > a")?.getAttribute("href")).toBe(path);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("advances only within this game and stops without a spectator or queue session", async () => {
    vi.useFakeTimers();
    joined.length = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      const round = Number(url.split("/").at(-1));
      return Response.json({ ...feed, table: game, rerun: true, round, last: round === 2,
        events: fixture.events.map(e => e.e === "round_end" ? { ...e, game_over: false } : e) });
    }));
    await act(async () => root.render(<LadderGame game={game} initial={1} />));
    for (const n of [1, 2]) {
      expect(tabs()).toHaveLength(4);
      for (let i = 0; i < 40; i++) await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="Next trick"]')?.click(); });
      expect(!!host.querySelector("dialog .primary")).toBe(n === 1);
      await act(async () => { await vi.advanceTimersByTimeAsync(CARD_HOLD_MS + FOLLOW_MS); });
      expect(location.pathname).toBe(`${path}/2`);
      expect(document.title).toBe("Round 2 · Replay · Sheng Ji");
      expect(canonical.href).toBe(`https://playshengji.com${path}/2`);
    }
    expect(urls).toEqual([1, 2].map(n => `/api${path}/rounds/${n}`));
    expect(joined).toEqual([]);
    expect(beacons).toEqual([]);
  });

  const row = (round: number) => ({ round, winner_team: 1, level_change: 2, banker: 0, trump: "H", trump_rank: "2" });
  const listing = (rounds: number, live: boolean) => ({ players: feed.players, levels: ["2", "4"], winner_team: null, forfeited: [], live,
    rounds: Array.from({ length: rounds }, (_, i) => row(i + 1)) });

  it("follows a live game's list and links to its latest finished round", async () => {
    vi.useFakeTimers();
    let done = 0;
    const answer = vi.fn(async () => Response.json(listing(done, true)));
    vi.stubGlobal("fetch", answer);
    await act(async () => root.render(<LadderGame game={game} initial={0} />));
    expect(host.querySelector(".ladder-game-label .tag.live")?.textContent).toBe("Live");
    expect(document.title).toContain("· Live ·");
    expect(host.querySelector(".in-play")?.textContent).toContain("Round 1 in play");
    expect(host.querySelector(".in-play a")?.getAttribute("href")).toBe(`${path}/1`);
    done = 2;
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS); });
    expect(host.querySelector(".in-play")?.textContent).toContain("Round 3 in play");
    expect(host.querySelector(".in-play a")?.getAttribute("href")).toBe(`${path}/2`);
    answer.mockImplementation(async () => new Response("", { status: 502 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS); });
    expect(host.querySelectorAll("ol li")).toHaveLength(2);
    answer.mockImplementation(async () => Response.json(listing(3, false)));
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS); });
    expect(host.querySelector(".in-play")).toBeNull();
    const reads = answer.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS * 3); });
    expect(answer).toHaveBeenCalledTimes(reads);
  });

  it("waits for the round in play, then opens it", async () => {
    vi.useFakeTimers();
    let done = 1;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/rounds")) return Response.json(listing(done, true));
      const round = Number(url.split("/").at(-1));
      return round > done ? new Response("", { status: 404 })
        : Response.json({ ...feed, table: game, rerun: true, round, last: false });
    }));
    await act(async () => root.render(<LadderGame game={game} initial={2} />));
    expect(host.querySelector('[role="status"]')?.textContent).toBe("Round 2 in play");
    expect(host.querySelector(".in-play a")).toBeNull();
    expect(tabs()).toHaveLength(0);
    done = 2;
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS); });
    expect(tabs()).toHaveLength(4);
    expect(host.querySelector(".in-play")).toBeNull();
  });

  it.each([[true], [false]])("opens a round that finishes between the two reads (game still live: %s)", async (live) => {
    let asked = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/rounds")) return Response.json(listing(2, live));
      asked += 1;
      return asked === 1 ? new Response("", { status: 404 })
        : Response.json({ ...feed, table: game, rerun: true, round: 2, last: !live });
    }));
    await act(async () => root.render(<LadderGame game={game} initial={2} />));
    expect(tabs()).toHaveLength(4);
    expect(asked).toBe(2);
  });

  it("asks only once more for a listed round that has no replay", async () => {
    vi.useFakeTimers();
    const answer = vi.fn(async (url: string) => url.endsWith("/rounds")
      ? Response.json(listing(2, true)) : new Response("", { status: 404 }));
    vi.stubGlobal("fetch", answer);
    await act(async () => root.render(<LadderGame game={game} initial={2} />));
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS * 3); });
    expect(host.querySelector('[role="status"]')?.textContent).toBe("Couldn't open a table");
    expect(answer).toHaveBeenCalledTimes(3);
  });

  it("stops waiting when the awaited round is listed without a replay, but not when a read fails", async () => {
    vi.useFakeTimers();
    let done = 1, down = false;
    const answer = vi.fn(async (url: string) => down ? new Response("", { status: 502 })
      : url.endsWith("/rounds") ? Response.json(listing(done, true)) : new Response("", { status: 404 }));
    vi.stubGlobal("fetch", answer);
    await act(async () => root.render(<LadderGame game={game} initial={2} />));
    down = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS); });
    expect(host.querySelector('[role="status"]')?.textContent).toBe("Round 2 in play");
    down = false;
    done = 2;
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_MS * 4); });
    expect(host.querySelector('[role="status"]')?.textContent).toBe("Couldn't open a table");
    // two on opening, one while the server was down, then three for the listed round
    expect(answer).toHaveBeenCalledTimes(6);
  });

  it("returns to the list when no round followed", async () => {
    history.replaceState(null, "", `${path}/2`);
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/rounds")
      ? Response.json(listing(1, false)) : new Response("", { status: 404 })));
    await act(async () => root.render(<LadderGame game={game} initial={2} />));
    expect(location.pathname).toBe(path);
    expect(host.querySelectorAll("ol li")).toHaveLength(1);
    expect(host.querySelector(".in-play")).toBeNull();
  });
});
