// The board an account put in use reaches the bundled offline page through
// the native store; a guest, an account not shown the boards and a client
// that does not know the board all see Classic.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState, AuthUser } from "../auth";
import { OWN_BOARD_KEY as KEY } from "./own";

let native: Map<string, string>;

/** A fresh page on an origin of its own, in the app. */
async function page(local: Record<string, string> = {}) {
  localStorage.clear();
  for (const [k, v] of Object.entries(local)) localStorage.setItem(k, v);
  vi.resetModules();
  return import("./own");
}

const user = (board: string | undefined, boards = true) => (
  { name: "A", email: "a@x", ...(board ? { board } : {}), features: { collection: true, ...(boards ? { boards } : {}) } }) as unknown as AuthUser;
const signedIn = (u: AuthUser): AuthState => ({ status: "in", clientId: null, user: u });
const OUT: AuthState = { status: "out", clientId: null, user: null };

beforeEach(() => {
  native = new Map();
  const store = {
    get: ({ key }: { key: string }) => Promise.resolve({ value: native.get(key) ?? null }),
    set: ({ key, value }: { key: string; value: string }) => { native.set(key, value); return Promise.resolve(); },
  };
  (window as unknown as { Capacitor?: unknown }).Capacitor = {
    isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "Preferences", registerPlugin: () => store,
  };
});
afterEach(() => {
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  localStorage.clear();
});

describe("Classic Felt's lamp and deck", () => {
  it("show with the boards, or for everyone at the server's word, and to nobody else", async () => {
    const { classicDressed } = await import("./own");
    expect([OUT, signedIn(user("classic", false)), signedIn(user("classic")), { ...OUT, classic: true as const }].map(classicDressed)).toEqual([false, false, true, true]);
  });
});

describe("the board in use", () => {
  it("is the account's, only while the server shows it the boards", async () => {
    const own = await page();
    expect(own.ownBoard(signedIn(user("newyear"))).id).toBe("newyear");
    expect(own.ownBoard(signedIn(user("newyear", false))).id).toBe("classic");
    expect(own.ownBoard(signedIn(user("a-later-board"))).id).toBe("classic");
    expect(own.ownBoard(OUT).id).toBe("classic");
    expect(own.boardsShown(OUT)).toBe(false);
    expect(own.boardsShown({ ...OUT, boards: true })).toBe(true);
  });

  it("reaches the bundled page, and goes with a refund or a sign-out", async () => {
    const hosted = await page();
    hosted.rememberOwnBoard(user("newyear"));
    await hosted.ownBoardSaved();
    expect(native.get(KEY)).toBe("newyear");
    const bundled = await page();
    await bundled.loadOwnBoard();
    expect(bundled.ownBoard(OUT).id).toBe("newyear");

    const back = await page({ [KEY]: "newyear" });
    back.rememberOwnBoard(user("classic"));
    await back.ownBoardSaved();
    const again = await page({ [KEY]: "newyear" });
    await again.loadOwnBoard();
    expect(again.ownBoard(OUT).id).toBe("classic");

    const out = await page({ [KEY]: "newyear" });
    out.forgetOwnBoard();
    expect(out.ownBoard(OUT).id).toBe("classic");
  });

  it("an older bundled page draws a kept board it does not know as Classic", async () => {
    native.set(KEY, "a-later-board");
    const bundled = await page();
    await bundled.loadOwnBoard();
    expect(bundled.ownBoard(OUT).id).toBe("classic");
  });

  it("a sign-out wins over a native read still out", async () => {
    native.set(KEY, "newyear");
    const own = await page();
    const read = own.loadOwnBoard();
    own.forgetOwnBoard();
    await read;
    expect(own.ownBoard(OUT).id).toBe("classic");
  });

  it("stores nothing for an account that never had a board", async () => {
    const own = await page();
    own.rememberOwnBoard(user("classic"));
    own.rememberOwnBoard(user(undefined, false));
    own.forgetOwnBoard();
    await own.ownBoardSaved();
    expect(native.size).toBe(0);
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});
