// Every way sign-in can end with nobody signed in, and whether that is an
// answer: what the device keeps for its own tables changes only on a sure one.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "./auth";
import { deviceRing, loadOwnBoard, OWN_BOARD_KEY } from "./boards/own";
import { deviceLook, loadOwnLook, OWN_LOOK_KEY } from "./companion/own";
import { guestLookFor } from "./companion/look";
import { deviceKey } from "./deviceKey";
import { useBoardSounds } from "./boards/sounds/access";
import { soundHost } from "./boards/sounds/host";
import { viewerScope } from "./home/session";

vi.mock("./ws", () => ({ conn: { reconnect: () => {} } }));

type Answer = number | "down" | { status: number; body: unknown };
const ANN = { name: "Ann", email: "a@x", features: { boards: true, sounds: true }, board: "koi" };
/** What each address answers: a status with no body, one with a body, or no connection. */
let answers: Record<string, Answer>;
let token: string | null;
let keychainDown = false;

beforeEach(() => {
  auth.reset();
  localStorage.clear();
  [token, keychainDown] = ["tok", false];
  vi.stubGlobal("fetch", async (url: string) => {
    const got = answers[url.replace("/api/", "")] ?? 404;
    if (got === "down") throw new TypeError("offline");
    const { status, body } = typeof got === "number" ? { status: got, body: undefined } : got;
    return { status, json: async () => { if (body === undefined) throw new Error("no body"); return body; } };
  });
});
afterEach(() => { vi.unstubAllGlobals(); auth.reset(); });

/** The iOS app, where a launch signs in with the Keychain's token. */
function inTheApp(preferences = new Map<string, string>()): void {
  const store = {
    get: async ({ key }: { key: string }) => ({ value: preferences.get(key) }),
    set: async ({ key, value }: { key: string; value: string }) => { preferences.set(key, value); },
  };
  const plugin = { get: async () => { if (keychainDown) throw new Error("locked"); return { value: token }; }, set: async () => {}, remove: async () => { token = null; } };
  vi.stubGlobal("Capacitor", { isNativePlatform: () => true, getPlatform: () => "ios", isPluginAvailable: (n: string) => n === "ShengjiKeychain" || n === "Preferences", registerPlugin: (n: string) => n === "Preferences" ? store : plugin });
}
const config = (google: string | null) => ({ status: 200, body: { google_client_id: google, device_accounts: true } });
const signedIn = { status: 200, body: { user: ANN } };

/** After a launch with these answers: nobody signed in, whether that is sure, and the board still kept. */
async function launch(app: boolean, given: Record<string, Answer>) {
  if (app) inTheApp();
  answers = given;
  auth.state = { status: "loading", clientId: null, user: null };
  localStorage.setItem(OWN_BOARD_KEY, "koi");
  await auth.init();
  const { status, user, accountUnread } = auth.state;
  expect(user).toBeNull();
  return { sure: status !== "error" && accountUnread !== true, kept: localStorage.getItem(OWN_BOARD_KEY) !== null };
}

it.each([
  ["the config is down", { "auth/config": 503 }, false],
  ["there is no connection", { "auth/config": "down" }, false],
  ["the config is refused for now", { "auth/config": 429 }, false],
  ["the config comes back unreadable", { "auth/config": 200 }, false],
  ["the server has no sign-in", { "auth/config": 404 }, true],
  ["the server has no Google sign-in", { "auth/config": config(null) }, true],
  ["the session has no account", { "auth/config": config("cid"), me: 401 }, true],
  ["the account cannot be read", { "auth/config": config("cid"), me: 503 }, false],
  ["the account cannot be reached", { "auth/config": config("cid"), me: "down" }, false],
  ["the account comes back unreadable", { "auth/config": config("cid"), me: 200 }, false],
] as const)("on the website: %s", async (_, given, sure) => {
  expect((await launch(false, given)).sure).toBe(sure);
});

describe.each([["with Google sign-in", "cid"], ["with none", null]])("in the app %s", (_, google) => {
  const at = (device: Answer): Record<string, Answer> => ({ "auth/config": config(google), "auth/device": device, me: 401 });

  it.each([["down", 503], ["not reached", "down"], ["refused for now", 429], ["unreadable", 200]] as const)("a restore %s is no answer, and what the device kept stands", async (_how, device) => {
    expect(await launch(true, at(device))).toEqual({ sure: false, kept: true });
  });

  it.each([["the account is gone", 401], ["the server has device accounts off", 404]] as const)("%s: that is one", async (_how, device) => {
    expect((await launch(true, at(device))).sure).toBe(true);
  });

  it("no token is one, and a Keychain that cannot be read is not", async () => {
    keychainDown = true;
    expect(await launch(true, at(signedIn))).toEqual({ sure: false, kept: true });
    auth.reset();
    [keychainDown, token] = [false, null];
    expect((await launch(true, at(signedIn))).sure).toBe(true);
  });
});

it.each([401, 404, 503])("without Google, only a rejected secret clears both offline choices (device %i)", async (status) => {
  const preferences = new Map<string, string>();
  inTheApp(preferences);
  answers = { "auth/config": config(null), "auth/device": status };
  for (const [key, value] of [[OWN_BOARD_KEY, "koi"], [OWN_LOOK_KEY, "tractor/jade"]] as const) {
    localStorage.setItem(key, value);
    preferences.set(key, value);
  }
  await auth.init();
  const expected = status === 401 ? [undefined, guestLookFor(deviceKey())] : ["koi", "tractor/jade"];
  expect([deviceRing(), deviceLook()]).toEqual(expected);
  // The bundled page has its own local storage and reads the shared native store.
  localStorage.setItem(OWN_BOARD_KEY, "koi");
  localStorage.setItem(OWN_LOOK_KEY, "tractor/jade");
  await Promise.all([loadOwnBoard(), loadOwnLook()]);
  expect([deviceRing(), deviceLook()]).toEqual(expected);
});

it("a sign-out, a session the server ended and a deleted account are, after a launch that was not", async () => {
  answers = { "auth/config": config("cid"), me: 503, "auth/logout": { status: 200, body: {} } };
  for (const leave of [() => auth.signOut(), () => { auth.sessionExpired(viewerScope(auth.state)); }, () => { auth.deleted(); }]) {
    auth.reset();
    await auth.init();
    expect(auth.state.accountUnread).toBe(true);
    auth.signedIn({ ...ANN, picture: null, display_name: null, name_shown: "Ann" });
    await leave();
    expect([auth.state.status, auth.state.accountUnread]).toEqual(["out", undefined]);
  }
});

describe("whether boards are heard after a launch", () => {
  /** What the page then does, and what it leaves for the next one. */
  async function heard() {
    const root = createRoot(document.createElement("div"));
    await act(async () => { root.render(createElement(() => { useBoardSounds(); return null; })); });
    const on = soundHost() !== null;
    act(() => root.unmount());
    return [on, localStorage.getItem("shengji.boardSounds")];
  }
  const forAll = (google: string | null): Answer => ({ status: 200, body: { google_client_id: google, device_accounts: true, sounds: true } });
  const FAILED = [["down", "down"], ["503", 503], ["unreadable", 200], ["refused for now", 429]] as const;

  it.each(FAILED)("on for everyone stays on with the account's read %s", async (_, me) => {
    await launch(false, { "auth/config": forAll("cid"), me });
    expect(await heard()).toEqual([true, "on"]);
  });

  it.each(FAILED.flatMap(([how, device]) => [[how, "cid", device], [how, null, device]] as const))("and in the app with the restore %s too (Google: %s)", async (_, google, device) => {
    await launch(true, { "auth/config": forAll(google), "auth/device": device, me: "down" });
    expect(await heard()).toEqual([true, "on"]);
  });

  it.each(FAILED)("with the config's read %s, the last sure answer stands, whichever it was", async (_, answer) => {
    for (const was of ["on", "off", null]) {
      auth.reset();
      if (was) localStorage.setItem("shengji.boardSounds", was);
      else localStorage.removeItem("shengji.boardSounds");
      await launch(false, { "auth/config": answer, me: "down" });
      expect(await heard()).toEqual([was === "on", was]);
    }
  });

  it("goes off when it is asked again and the server no longer says so", async () => {
    await launch(false, { "auth/config": forAll("cid"), me: "down" });
    expect(auth.state.status).toBe("error");
    answers = { "auth/config": config("cid"), me: 401 };
    await auth.init();
    expect(await heard()).toEqual([false, "off"]);
  });
});
