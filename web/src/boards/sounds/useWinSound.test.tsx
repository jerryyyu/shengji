// When a won round is heard at a real table: once, as its result arrives over
// the socket that brought the round, and never for a loss or an old result.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as audio from "../../audio";
import { state } from "../../components/tablePhone.testutil";
import type { GameState } from "../../protocol";
import { noteReceipt } from "../../stateReceipt";
import { setSoundHost } from "./host";
import * as player from "./player";

const callOff = vi.hoisted(() => vi.fn());
vi.mock("./player", () => ({ playAfterCalls: vi.fn(() => callOff), playSound: vi.fn(), loadSounds: vi.fn(() => Promise.resolve(null)), hushSounds: vi.fn() }));
vi.mock("../../ws", () => ({ conn: { status: "open", generation: 1, send: () => true, reconnect: () => {}, chatHistory: () => [],
  subscribe: () => () => {}, subscribeStatus: () => () => {} } }));
const { default: Table } = await import("../../components/Table");

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const heard = () => vi.mocked(player.playAfterCalls).mock.calls.map(([set, when]) => `${set}/${when}`);
/** A frame as App hands it over, brought by socket `generation`. */
const deliver = (s: GameState, generation = 1) => act(async () => { noteReceipt(s, generation); root.render(<Table state={s} />); });
const playing = (over: Partial<GameState> = {}) => state({ phase: "play", turn: 1, ...over });
/** The round's end; you are on team 0. */
const ended = (winner_team: 0 | 1, point_scored = false, over: Partial<GameState> = {}) => state({ phase: "round_end", turn: null, ...over,
  round_result: { attacker_points: 40, kitty_points: 0, kitty_cards: [], winner_team, level_change: 1, next_banker: 1,
    new_levels: ["3", "2"], games_won: [0, 0], point_scored, game_over: point_scored } });

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.setItem("shengji.coach", "off");
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  audio.setMuted(false);
  setSoundHost(audio);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setSoundHost(null);
  audio.setMuted(false);
  vi.useRealTimers();
  localStorage.clear();
  for (const method of ["showModal", "close"]) Reflect.deleteProperty(HTMLDialogElement.prototype, method);
});

it("a round your side wins is heard once, and the next one again, at a table with no board", async () => {
  await deliver(playing());
  await deliver(ended(0));
  await deliver(ended(0));
  expect(heard()).toEqual(["round/won"]);
  await deliver(playing());
  await deliver(ended(0));
  expect(heard()).toEqual(["round/won", "round/won"]);
});

it("a game your side wins has its own sound instead", async () => {
  await deliver(playing());
  await deliver(ended(0, true));
  expect(heard()).toEqual(["round/game"]);
});

it("a round or a game lost is silent, and so is a newcomer still waiting for a seat", async () => {
  for (const end of [ended(1), ended(1, true), ended(0, false, { joining_you: true })]) {
    await deliver(playing());
    await deliver(end);
  }
  expect(heard()).toEqual([]);
});

describe("an old result", () => {
  it("is silent at a table opened onto it", async () => {
    await deliver(ended(0));
    await deliver(ended(0));
    expect(heard()).toEqual([]);
  });

  it("is silent where a reconnect brings it, and the round after that one is heard", async () => {
    await deliver(playing());
    await deliver(ended(0), 2);
    await deliver(ended(0), 2);
    expect(heard()).toEqual([]);
    await deliver(playing(), 2);
    await deliver(ended(0), 2);
    expect(heard()).toEqual(["round/won"]);
  });

  it("is not heard again where a reconnect brings back one that was", async () => {
    await deliver(playing());
    await deliver(ended(0));
    await deliver(ended(0), 2);
    expect(heard()).toEqual(["round/won"]);
  });
});

describe("the switches", () => {
  it.each([["Sound off", () => { audio.setMuted(true); }], ["the server's switch off", () => { setSoundHost(null); }]])("%s: nothing is heard or fetched, nor when it is turned on over the result", async (_, off) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    off();
    await deliver(playing());
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    await deliver(ended(0));
    expect([heard(), vi.mocked(player.loadSounds).mock.calls]).toEqual([[], []]);
    await act(async () => { audio.setMuted(false); setSoundHost(audio); });
    expect(heard()).toEqual([]);
  });

  it("on: the file is asked for once the table has settled, not as it opens", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await deliver(playing());
    expect(player.loadSounds).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(vi.mocked(player.loadSounds).mock.calls).toEqual([["round"]]);
  });
});

it("one still waiting for a call is called off by the next deal, and a table left is quiet", async () => {
  await deliver(playing());
  await deliver(ended(0));
  expect(callOff).not.toHaveBeenCalled();
  await deliver(playing());
  expect(callOff).toHaveBeenCalledTimes(1);
  expect(player.hushSounds).not.toHaveBeenCalled();
  await act(async () => { root.render(null); });
  expect(player.hushSounds).toHaveBeenCalledTimes(1);
});
