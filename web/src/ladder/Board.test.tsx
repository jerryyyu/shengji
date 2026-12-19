import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import Board from "./Board";

const anchor = { id: "h_r56", name: "House R56", rank: 1, rating: 1059, rounds: 200,
  pinned: true, provisional: false, ci95: [1059, 1059] };
const fresh = { ...anchor, id: "b_000000000001", name: "<Bot>", rating: 1100, rank: null,
  pinned: false, provisional: true, ci95: [1010, 1190], description: "hidden" };
const game = { id: "g_0000000000000001", seats: ["A", "B", "C", "D"].map(name => ({ name })),
  ended_at: 1000, rounds: 5, rated: false };

afterEach(() => vi.unstubAllGlobals());

async function draw(status = 200, empty = false) {
  const host = document.createElement("div");
  const root = createRoot(host);
  const board = empty ? { bots: [], fit: null } : { bots: [anchor, fresh], fit: { at: 1200 } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("leaderboard")
    ? Response.json(board) : Response.json({ games: empty ? [] : [game] }, { status })));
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
  expect(rows[1].textContent).toContain("1100.0 ± 90.0");
  expect(board.textContent).not.toContain("hidden");
  expect(board.querySelector("bot")).toBeNull();
  expect(fetch).toHaveBeenCalledWith("/api/ladder/games/recent?current_engine=true", expect.anything());
  const replay = board.querySelector("a");
  expect(replay?.getAttribute("href")).toBe("/ladder/games/" + game.id);
  expect(replay?.textContent).toContain("A & C vs B & D");
  expect(replay?.textContent).toContain("Excluded from ratings");
});

it("distinguishes an empty fit from disabled and unavailable responses", async () => {
  expect((await draw(200, true)).textContent).toContain("No ratings yet");
  expect((await draw(503)).textContent).toBe("");
  expect((await draw(429)).textContent).toContain("Couldn’t load");
});
