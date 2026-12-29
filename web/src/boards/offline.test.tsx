// The boards where the app plays with no server: the bundled page's Classic
// Felt, the board kept for the tables the device serves, and the art loaded
// before the network goes.
import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState, AuthUser } from "../auth";

const OUT: AuthState = { status: "off", clientId: null, user: null };

async function page(protocol: "capacitor:" | "https:", kept?: string) {
  vi.resetModules();
  localStorage.clear();
  if (kept) localStorage.setItem("shengji.ownBoard", kept);
  vi.stubGlobal("location", { protocol, search: "", hash: "", pathname: "/", href: `${protocol}//localhost/`, host: "localhost" });
  return import("./own");
}

beforeEach(() => localStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

describe("the app's bundled page", () => {
  it("draws Classic Felt's lamp and deck, which a page with a server draws at its word", async () => {
    expect((await page("capacitor:")).classicDressed(OUT)).toBe(true);
    expect((await page("https:")).classicDressed(OUT)).toBe(false);
  });

  it("shows the board kept there, with its ring, and offers no other", async () => {
    const own = await page("capacitor:", "koi");
    expect([own.ownBoard(OUT).id, own.deviceRing(), own.boardsShown(OUT)]).toEqual(["koi", "koi", false]);
    expect((await page("capacitor:", "classic")).deviceRing()).toBeUndefined();
    expect((await page("capacitor:")).deviceRing()).toBeUndefined();
  });
});

describe("the art loaded ahead", () => {
  it("is drawn at once later, with no request then", async () => {
    vi.resetModules();
    const load = vi.fn(() => Promise.resolve({ default: { widgets: [] } }));
    const { loadAhead, useArt } = await import("./useArt");
    const board = { id: "koi", sale: "sold", names: {}, drawn: { kind: "art", tokens: {}, load } } as unknown as Parameters<typeof loadAhead>[0];
    await loadAhead(board);
    const { renderToString } = await import("react-dom/server");
    const { createElement } = await import("react");
    const Probe = () => createElement("i", null, useArt(board) ? "art" : "none");
    expect(renderToString(createElement(Probe))).toContain("art");
    await loadAhead(board);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("brings the pictures it draws, once each, and does not wait on them", async () => {
    vi.resetModules();
    const asked: string[] = [];
    vi.stubGlobal("Image", class { set src(src: string) { asked.push(src); } });
    const { BOARDS } = await import("./registry");
    const { loadAhead } = await import("./useArt");
    await loadAhead(BOARDS.find((b) => b.id === "market")!);
    expect(new Set(asked).size).toBe(asked.length);
    expect(asked.map((src) => src.split("/").pop()).sort()).toEqual(["bulbs", "corner_bl", "corner_br", "corner_tl", "corner_tr", "cupwet", "grain", "lamp", "neon", "puff", "refl_bl", "refl_br", "refl_tl", "refl_tr", "ring",
      "steamL", "steamM", "steamR", "tray", "warm", "wash0", "wash1", "wash2", "wash3", "wet_b", "wet_c", "wet_l", "wet_r"].map((n) => `${n}.webp`));
  });

  it("brings each of a painted board's own pictures", async () => {
    vi.resetModules();
    const asked: string[] = [];
    vi.stubGlobal("Image", class { set src(src: string) { asked.push(src); } });
    const { BOARDS } = await import("./registry");
    const { loadAhead } = await import("./useArt");
    await loadAhead(BOARDS.find((b) => b.id === "koi")!);
    expect(asked.map((src) => src.split("/").pop()).sort()).toEqual(readdirSync(join(dirname(fileURLToPath(import.meta.url)), "art/koi")).filter((f) => f.endsWith(".webp")).sort());
  });

  it("does not fail where a file does not arrive", async () => {
    vi.resetModules();
    const { loadAhead } = await import("./useArt");
    const board = { id: "market", drawn: { kind: "art", load: () => Promise.reject(new Error("offline")) } } as unknown as Parameters<typeof loadAhead>[0];
    await expect(loadAhead(board)).resolves.toBeDefined();
  });
});

describe("who the bundled page draws you as", () => {
  const account = (look: string) => ({ name: "A", email: "a@x", look, features: { collection: true } }) as unknown as AuthUser;
  const draws = async () => (await import("../companion/own")).ownLook(null);

  it("is the companion your account last had in use, one you bought included", async () => {
    await page("capacitor:");
    (await import("../companion/own")).rememberOwnLook(account("rabbit/lotus"));
    expect(await draws()).toBe("rabbit/lotus");
  });

  it("is a free companion, the same each time, for someone who never signed in", async () => {
    await page("capacitor:");
    const { FREE_KINDS, parseLook } = await import("../companion/look");
    const first = await draws();
    expect(FREE_KINDS).toContain(parseLook(first).kind);
    expect(await draws()).toBe(first);
  });

  it("is no longer a refunded one once the app has been online, nor any account's after a sign-out", async () => {
    await page("capacitor:");
    const own = await import("../companion/own");
    own.rememberOwnLook(account("rabbit/lotus"));
    own.rememberOwnLook(account("bun/plain"));
    expect(await draws()).toBe("bun/plain");
    own.forgetOwnLook();
    expect(await draws()).toBe(own.deviceLook());
    expect(await draws()).not.toContain("rabbit");
  });

  it("is a guest's own on a page with a server, whatever is kept", async () => {
    await page("https:");
    const own = await import("../companion/own");
    own.rememberOwnLook(account("rabbit/lotus"));
    expect(await draws()).not.toContain("rabbit");
  });
});
