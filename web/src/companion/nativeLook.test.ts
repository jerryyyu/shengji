// The app's two launch paths, the hosted page and the bundled offline page,
// are two origins with two localStorages and one native store (Capacitor
// Preferences). The bundled page never loads the account, so the look the
// hosted page last confirmed reaches its tables through the native store,
// read before the first render.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { COMPANIONS, DEFAULT_LOOK } from "./look";
import { NearbySocket } from "../offline/server/nearby/socket";
import { NearbyTable } from "../offline/server/nearby/testkit";
import { setNearbyForTests } from "../offline/server/nearby/flag";
import type { AuthUser } from "../auth";
import { deviceKey } from "../deviceKey";
import { guestLookFor } from "./look";

vi.mock("../ws", () => ({ conn: { reconnect: () => {}, send: () => true } }));

type OwnModule = typeof import("./own");
type Frame = Record<string, unknown> & { type: string };

const KEY = "shengji.ownLook";
const BUN = `bun/${COMPANIONS.bun[1]}`;
let native: Map<string, string>;
/** Set: each native read waits until the test answers it. */
let held: (() => void)[] | null;
const origins = new Map<string, Record<string, string>>();
let current = "";

function installBridge() {
  const store = {
    get: ({ key }: { key: string }) => {
      if (held === null) return Promise.resolve({ value: native.get(key) ?? null });
      const queue = held;
      return new Promise((resolve) => queue.push(() => resolve({ value: native.get(key) ?? null })));
    },
    set: ({ key, value }: { key: string; value: string }) => { native.set(key, value); return Promise.resolve(); },
    remove: ({ key }: { key: string }) => { native.delete(key); return Promise.resolve(); },
  };
  (window as unknown as { Capacitor?: unknown }).Capacitor = {
    isNativePlatform: () => true,
    isPluginAvailable: (name: string) => name === "Preferences",
    registerPlugin: (name: string) => (name === "Preferences" ? store : {}),
  };
}

/** Leaves the current origin (keeping its storage) and opens `name` as a
 *  fresh page: its own localStorage and freshly imported modules. */
async function open(name: string): Promise<OwnModule> {
  if (current) {
    const saved: Record<string, string> = {};
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)!;
      saved[k] = localStorage.getItem(k)!;
    }
    origins.set(current, saved);
  }
  localStorage.clear();
  for (const [k, v] of Object.entries(origins.get(name) ?? {})) localStorage.setItem(k, v);
  current = name;
  vi.resetModules();
  return import("./own");
}

const user = (look: string) => ({ name: "Jerry", email: "j@x", picture: null, look }) as unknown as AuthUser;

/** The bundled page's solo table, on the page's own on-device server. */
async function soloLooks(): Promise<unknown[]> {
  const { LocalSocket } = await import("../offline/server/socket");
  const frames: Frame[] = [];
  const sock = new LocalSocket();
  sock.onmessage = (ev) => frames.push(JSON.parse(ev.data as string) as Frame);
  sock.onopen = () => sock.send(JSON.stringify({ type: "create_room", name: "Me", start: true }));
  await vi.waitFor(() => expect(frames.some((f) => f.type === "room")).toBe(true));
  const room = frames.find((f) => f.type === "room")!;
  sock.close();
  return (room.players as { look: string | null }[]).map((p) => p.look);
}

/** The look a joiner's socket, built with this page's look as the app's is,
 *  sends in its hello, and the one the host then shows for its seat. */
async function nearbyJoinLook(own: OwnModule): Promise<{ hello: unknown; shown: unknown }> {
  const t = new NearbyTable(11, 1);
  await t.open();
  const sock = new NearbySocket(t.fake, t.code, null, t.clock, null, () => ({ look: own.deviceLook() }));
  const frames: Frame[] = [];
  sock.onmessage = (ev) => frames.push(JSON.parse(ev.data as string) as Frame);
  sock.onopen = () => sock.send(JSON.stringify({ type: "table_join", code: t.code, name: "Ann", expect: "room" }));
  await t.settle(() => frames.some((f) => f.type === "room"), 50_000);
  const wire = t.fake.wire.find((w) => w.from !== "host" && w.text.includes("nearby_hello"))!;
  const room = frames.filter((f) => f.type === "room").pop()!;
  return {
    hello: (JSON.parse(wire.text) as { look?: unknown }).look,
    shown: (room.players as { seat: number; look: unknown }[]).find((p) => p.seat === 1)?.look,
  };
}

beforeEach(() => {
  native = new Map();
  held = null;
  origins.clear();
  current = "";
  localStorage.clear();
  installBridge();
  setNearbyForTests(true);
});

afterEach(() => {
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  setNearbyForTests(null);
  localStorage.clear();
});

describe("the account's look across the app's two origins", () => {
  it("hosted equip, then a bundled cold start: the solo room and the nearby join wear it", async () => {
    const hosted = await open("https://playshengji.com");
    hosted.rememberOwnLook(user(BUN));
    await hosted.ownLookSaved();
    expect(native.get(KEY)).toBe(BUN);

    const bundled = await open("capacitor://localhost");
    // this origin's own storage has nothing: without the native read it would be the guest look
    expect(localStorage.getItem(KEY)).toBeNull();
    await bundled.loadOwnLook();
    expect(bundled.deviceLook()).toBe(BUN);
    expect((await soloLooks())[0]).toBe(BUN);
    expect(await nearbyJoinLook(bundled)).toEqual({ hello: BUN, shown: BUN });
  });

  it("a confirmed sign-out on either origin reaches the other", async () => {
    const hosted = await open("https://playshengji.com");
    hosted.rememberOwnLook(user(BUN));
    await hosted.ownLookSaved();
    const bundled = await open("capacitor://localhost");
    await bundled.loadOwnLook();
    expect(bundled.deviceLook()).toBe(BUN);

    const back = await open("https://playshengji.com");
    back.forgetOwnLook();
    await back.ownLookSaved();
    expect(native.get(KEY)).toBe("");

    const again = await open("capacitor://localhost");
    expect(localStorage.getItem(KEY)).toBe(BUN);
    await again.loadOwnLook();
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(again.deviceLook()).not.toBe(BUN);
  });

  it("an empty native store takes this origin's kept look; an unknown stored one is the default", async () => {
    // an install whose page kept a look before the native store held one
    await open("https://playshengji.com");
    localStorage.setItem(KEY, BUN);
    const page = await open("https://playshengji.com");
    expect(localStorage.getItem(KEY)).toBe(BUN);
    await page.loadOwnLook();
    await page.ownLookSaved();
    expect(native.get(KEY)).toBe(BUN);

    native.set(KEY, "constructor/x");
    const bundled = await open("capacitor://localhost");
    await bundled.loadOwnLook();
    expect(bundled.deviceLook()).toBe(DEFAULT_LOOK);
  });

  it("a 401 from /api/me on the hosted page clears the look on both origins", async () => {
    const hosted = await open("https://playshengji.com");
    hosted.rememberOwnLook(user(BUN));
    await hosted.ownLookSaved();
    const { auth } = await import("../auth");
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const answer = url === "/api/auth/config" ? { status: 200, body: { google_client_id: "cid" } }
        : url === "/api/me" ? { status: 401, body: { detail: "Not signed in." } } : { status: 404, body: null };
      return { status: answer.status, json: async () => answer.body } as Response;
    }) as typeof fetch;
    await auth.init();
    expect(auth.state.status).toBe("out");
    const own = await import("./own");
    await own.ownLookSaved();
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(native.get(KEY)).toBe("");
  });
});

describe("a native read slower than the first render", () => {
  const CHICK = `chick/${COMPANIONS.chick[0]}`;
  const guest = () => guestLookFor(deviceKey());

  /** The bundled page with `local` kept on its origin and `stored` natively,
   *  opened with its native read held. */
  async function bundledHeld(local: string | null, stored: string | null): Promise<OwnModule> {
    await open("capacitor://localhost");
    if (local) localStorage.setItem(KEY, local);
    if (stored !== null) native.set(KEY, stored);
    held = [];
    const page = await open("capacitor://localhost");
    await page.loadOwnLook(5);
    expect(held).toHaveLength(1);
    return page;
  }
  const answer = () => { const queue = held!; held = null; for (const go of queue) go(); };

  it("shows the guest look at the timeout, not this origin's stale copy, and the signed-out answer clears it when it comes", async () => {
    const page = await bundledHeld(BUN, "");
    expect(page.deviceLook()).toBe(guest());
    answer();
    await page.ownLookRead();
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(page.deviceLook()).toBe(guest());
  });

  it("applies the account's look when the late answer brings it", async () => {
    const page = await bundledHeld(null, BUN);
    expect(page.deviceLook()).toBe(guest());
    answer();
    await page.ownLookRead();
    expect(page.deviceLook()).toBe(BUN);
  });

  it("a sign-in on the page before the late answer wins over it", async () => {
    const page = await bundledHeld(null, BUN);
    page.rememberOwnLook(user(CHICK));
    expect(page.deviceLook()).toBe(CHICK);
    answer();
    await page.ownLookRead();
    expect(page.deviceLook()).toBe(CHICK);
    expect(localStorage.getItem(KEY)).toBe(CHICK);
  });

  it("a sign-out on the page before the late answer wins over it", async () => {
    const page = await bundledHeld(BUN, BUN);
    page.forgetOwnLook();
    answer();
    await page.ownLookRead();
    expect(page.deviceLook()).toBe(guest());
  });
});
