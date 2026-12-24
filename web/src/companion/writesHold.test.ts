// A look, a table or the companions switch is stored on the account that chose it, or on none.
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("../ws", async (real) => ({ ...await real<typeof import("../ws")>(), conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

import { auth, identityTurn } from "../auth";
import type { AuthUser } from "../auth";
import { equip, putBoard } from "./writes";

const user = (name: string): AuthUser => ({ name, email: "", picture: null, display_name: null, name_shown: name, look: "bun/plain", linked: false });
let puts: { look?: string; board?: string }[];
let answer: () => Promise<Response>;
const tick = () => new Promise((r) => setTimeout(r));

beforeEach(() => {
  auth.reset();
  puts = [];
  answer = async () => Response.json(user("A"));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url !== "/api/me/look") return Response.json(auth.state.user);
    puts.push(JSON.parse(String(init?.body)));
    return answer();
  });
  auth.signedIn(user("A"));
});
afterEach(() => { vi.unstubAllGlobals(); });

it("a choice waiting for the one before it is not sent once somebody else is signing in", async () => {
  let give: (r: Response) => void = () => {};
  answer = () => new Promise((r) => { give = r; });
  const one = equip("bun/taro", true);
  const two = equip("chick/yellow", true);
  let end: () => void = () => {};
  const turn = identityTurn(() => new Promise<void>((r) => { end = r; }));
  give(Response.json({ ...user("A"), look: "bun/taro" }));
  await expect(one).resolves.toBe(true);
  await expect(two).rejects.toThrow("Couldn't save that.");
  expect(puts).toEqual([{ look: "bun/taro" }]);
  expect(auth.state.user?.look).toBe("bun/taro");         // the page shows what was stored
  end();
  await turn;
});

it("a tap as somebody is signing in stores nothing and says so; after it came to nothing, the next one goes", async () => {
  let end: () => void = () => {};
  const turn = identityTurn(() => new Promise<void>((r) => { end = r; }));
  await expect(putBoard("koi")).rejects.toThrow("Couldn't save that.");
  expect(puts).toEqual([]);
  end();
  await turn;
  await tick();
  await putBoard("koi");
  expect(puts).toEqual([{ board: "koi" }]);
});

it("a colour read again first is not put in use by whoever signed in while it was read", async () => {
  let give: () => void = () => {};
  vi.stubGlobal("fetch", async (url: string) => {
    if (url === "/api/me/look") puts.push({});
    await new Promise<void>((r) => { give = r; });
    return Response.json({ ...user("A"), looks: [{ id: "tractor/orange", unlocked: true, needs: null }] });
  });
  const won = equip("tractor/orange", false);
  auth.signedIn(user("B"));
  give();
  await expect(won).resolves.toBe(false);
  expect(puts).toEqual([]);
});
