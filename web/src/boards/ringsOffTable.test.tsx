// A player's ring beside their name off the table (the leaderboard, Play's
// name chip, Me), and your own companion on the Collection's sample table.
import { act } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import AccountChip from "../components/AccountChip";
import { Row } from "../components/Leaderboard";
import MePage from "../components/MePage";
import { setCompanionMode } from "../companion/mode";
import type { LeaderRow } from "../ratings/api";
import { StageGame } from "./StageGame";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

const me = (over: Partial<AuthUser> = {}): AuthUser => ({ name: "Jerry", email: "j@x", picture: null, display_name: null, name_shown: "Jerry",
  look: "fox/orange", board: "koi", features: { collection: true, boards: true }, ...over });
const row = (over: Partial<LeaderRow> = {}): LeaderRow => ({ rank: 4, name: "Ann", rating: 1500, rounds: 9, levels_per_round: 0.1, provisional: false, you: false, look: "bun/plain", ...over });

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(async () => {
  globalThis.fetch = vi.fn(async () => ({ status: 401, json: async () => ({}) }) as Response) as typeof fetch;
  auth.reset();
  await act(async () => { auth.signedIn(me()); });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  auth.reset();
  window.localStorage.clear();
});
const draw = (node: ReactNode) => act(async () => { root.render(node); });
const ring = () => host.querySelector<SVGElement>(".avatar-portrait > .ring");
const board = () => ring()?.dataset["ring"];
const change = (over: Partial<AuthUser>) => act(async () => { auth.updated(me(over)); });

describe("your own ring", () => {
  it.each([
    ["Play's name chip", () => <AccountChip user={auth.state.user!} />],
    ["Me", () => <MePage section="stats" />],
    ["your leaderboard row, whatever ring it was loaded with", () => <ul><Row row={row({ you: true, ring: "market" })} /></ul>],
  ])("is round your picture in %s, at rest, and follows the board you use", async (_where, page) => {
    await draw(page());
    await vi.waitFor(() => expect(board()).toBe("koi"));
    expect(ring()!.getAttribute("class")).toBe("ring ring-rest");
    await change({ board: "newyear" });
    expect(board()).toBe("newyear");
    await change({ board: "classic" });
    expect(ring()).toBeNull();
    await change({ features: { collection: true } });       // no longer shown the boards
    expect(ring()).toBeNull();
  });
});

describe("another player's leaderboard row", () => {
  it("has the ring the server sent, still", async () => {
    await draw(<ul><Row row={row({ ring: "market" })} /></ul>);
    await vi.waitFor(() => expect(board()).toBe("market"));
    expect(ring()!.getAttribute("class")).toBe("ring ring-rest");
  });

  it("has none it was not sent, nor one this build does not draw, and is then as it was", async () => {
    await draw(<ul><Row row={row()} /></ul>);
    const plain = host.innerHTML;
    expect(plain).not.toContain("ring");
    await draw(<ul><Row row={row({ ring: "a-later-board" })} /></ul>);
    expect(host.innerHTML).toBe(plain);
  });

  it("keeps the picture it drew before its ring arrived", async () => {
    await draw(<ul><Row row={row()} /></ul>);
    const picture = host.querySelector(".portrait");
    await draw(<ul><Row row={row({ ring: "koi" })} /></ul>);
    await vi.waitFor(() => expect(board()).toBe("koi"));
    expect(host.querySelector(".portrait")).toBe(picture);
  });
});

it("a ring at rest runs nothing and takes no room", () => {
  const css = readFileSync("src/boards/art/rings.css", "utf8");
  const still = css.indexOf(".ring.ring-rest * { animation: none; }");
  expect(still).toBeGreaterThan(css.lastIndexOf(".ring .ring-cup { animation"));
  expect(css).toMatch(/\.ring \{ position: absolute;/);
});

describe("the Collection's sample table", () => {
  const kinds = (sel: string) => [...host.querySelectorAll(`${sel} svg`)].map((s) => /cmp-(?!char)([a-z]+)/.exec(s.getAttribute("class") ?? "")?.[1]);
  const you = () => host.querySelector(".stage-you")?.parentElement?.querySelector("svg")?.outerHTML.replace(/_r_\w+_|«\w+»|:r\w+:/g, "");

  it("seats your own companion in your colour, live, and nobody else as it", async () => {
    await draw(<StageGame close={false} />);
    expect(kinds(".stage-figure")).toEqual(["rabbit", "bun", "dragon", "fox"]);
    const red = you();
    await change({ look: "fox/silver" });
    expect(kinds(".stage-figure")[3]).toBe("fox");
    expect(you()).not.toBe(red);
    for (const look of ["rabbit/jade", "dragon/jade", "bun/plain", "tractor/red"]) {
      await change({ look });
      const seated = kinds(".stage-figure");
      expect([seated[3], new Set(seated).size]).toEqual([look.split("/")[0], 4]);
    }
  });

  it("seats a guest's Bun as before", async () => {
    await act(async () => { auth.reset(); });
    await draw(<StageGame close={false} />);
    expect(kinds(".stage-figure")).toEqual(["rabbit", "fox", "dragon", "bun"]);
  });

  it("draws no companion for a player who turned them off, a guest too", async () => {
    await change({ companions: "off" });
    await draw(<StageGame close={false} />);
    expect(host.querySelector(".stage-figure")).toBeNull();
    expect(host.querySelectorAll(".stage-seat")).toHaveLength(3);
    await change({ companions: "team" });
    expect(host.querySelectorAll(".stage-figure")).toHaveLength(4);
    await act(async () => { auth.reset(); await setCompanionMode(null, "off"); });
    await draw(<StageGame key="guest" close={false} />);
    expect(host.querySelector(".stage-figure")).toBeNull();
  });
});
