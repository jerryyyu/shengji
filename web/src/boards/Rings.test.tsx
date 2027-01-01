// The ring round a player's picture: whose it is, when it plays, and that a
// table with none, or one this build does not know, is drawn as it was.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameState, StatePlayer } from "../protocol";
import type { AuthState } from "../auth";
import { OpponentPanel } from "../components/Table";
import PlayerRing from "./Rings";
import { ownRing } from "./own";

vi.mock("../companion/feature", async (real) => ({ ...await real<typeof import("../companion/feature")>(), useCompanions: () => true }));

const seats = (over: Partial<StatePlayer> & Record<string, unknown> = {}) => [0, 1, 2, 3].map((seat) => ({
  seat, name: `P${seat}`, is_bot: seat === 3, team: seat % 2, connected: true, cards_left: 20, controller: "human", look: seat === 3 ? null : "bun/plain",
  ...(seat === 1 ? over : {}) }));
const game = (over: object = {}, player: Record<string, unknown> = {}) => ({ room: "AB", you: 0, phase: "play", turn: 2, banker: 0, passed: [], players: seats(player),
  trick: null, last_trick: null, round_result: null, ...over }) as unknown as GameState;

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => { host = document.body.appendChild(document.createElement("div")); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); });
const ring = () => host.querySelector<SVGElement>(".ring");
const acts = () => ring()?.getAttribute("class");

describe("a ring", () => {
  const show = (state: GameState, board = "koi", team = 1) => act(() => { root.render(<PlayerRing board={board} size={20} state={state} team={team} />); });
  const over = (winner_team: number) => game({ phase: "round_end", turn: null, round_result: { winner_team } });
  const deal = game({ phase: "deal", turn: null });

  it("plays as its player sits down, then once for each round their team wins, as the result closes", () => {
    show(game());
    const first = ring();
    expect(acts()).toBe("ring ring-sit");
    show(over(1));
    expect(ring()).toBe(first);
    show(deal);
    const won = ring();
    expect([won === first, acts()]).toEqual([false, "ring ring-win"]);
    show(game());
    expect(ring()).toBe(won);
    show(over(0));
    show(deal);
    expect(ring()).toBe(won);                          // the other team's round
    show(over(1));
    show(game({ phase: "deal", room: "CD" }));
    expect(ring()).toBe(won);                          // another table
  });

  it("is drawn anew for another board, and not at all for one it does not know", () => {
    show(game());
    const koi = ring();
    show(game(), "market");
    expect([ring() === koi, ring()?.dataset["ring"]]).toEqual([false, "market"]);
    show(game(), "a-later-board");
    expect(host.innerHTML).toBe("");
  });

  it("plays the new board's own sit-down, though the last one had won, and still answers the next win", () => {
    show(over(1));
    show(deal);
    expect(acts()).toBe("ring ring-win");
    show(deal, "newyear");
    expect([ring()?.dataset["ring"], acts()]).toEqual(["newyear", "ring ring-sit"]);
    show(over(1), "newyear");
    show(deal, "newyear");
    expect(acts()).toBe("ring ring-win");
  });
});

describe("a seat at the table", () => {
  const draw = async (player: Record<string, unknown>, readOnly = false) => {
    const state = game({}, player);
    await act(async () => { root.render(<OpponentPanel key={JSON.stringify(player)} player={state.players[1]} state={state} readOnly={readOnly} />); });
    return host.innerHTML;
  };

  it("wears the ring its player is sent with, round the picture and nothing else", async () => {
    await draw({ ring: "newyear" });
    await vi.waitFor(() => expect(host.querySelector(".opp-portrait > .ring")).not.toBeNull());
    expect(host.querySelectorAll(".ring")).toHaveLength(1);
  });

  it("answers a round its player's team won", async () => {
    const at = (over: object) => act(async () => {
      const state = game(over, { ring: "koi" });
      root.render(<OpponentPanel player={state.players[1]} state={state} />);
    });
    await at({});
    await vi.waitFor(() => expect(acts()).toBe("ring ring-sit"));
    await at({ phase: "round_end", turn: null, round_result: { winner_team: 1 } });
    await at({ phase: "deal", turn: null });
    expect(acts()).toBe("ring ring-win");
  });

  it("is drawn the same, to the letter, with no ring, and with a field this build has never heard of", async () => {
    const plain = await draw({});
    expect(plain).not.toContain("ring-");
    expect(await draw({ halo: "koi", later: { nested: true } })).toBe(plain);
  });

  it("shows none on a watcher's table, a bot's seat or one its player left", async () => {
    for (const [player, readOnly] of [[{ ring: "koi" }, true], [{ ring: "koi", is_bot: true }, false], [{ ring: "koi", left: true }, false]] as const) {
      await draw(player, readOnly);
      expect(host.querySelector(".ring")).toBeNull();
    }
  });
});

describe("your own", () => {
  const signedIn = (board: string, boards = true) => ({ status: "in", clientId: null, user: { name: "A", board, features: { collection: true, boards } } }) as unknown as AuthState;
  it("is your board's, where that has one and you are shown the boards", () => {
    expect([signedIn("koi"), signedIn("classic"), signedIn("koi", false), { status: "out", clientId: null, user: null } as AuthState].map(ownRing)).toEqual(["koi", undefined, undefined, undefined]);
  });
});
