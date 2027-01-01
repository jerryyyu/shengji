import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  auth, checkDisplayName, effectiveName, fetchAuthConfig, fetchMe, firstName, loadGis, loginWithApple,
  loginWithGoogle, logout, NameRejected, newNonce, putLook, sha256Hex, updateDisplayName,
} from "./auth";
import { holdAccount } from "./forAccount";
import { setLanguageChoice } from "./i18n";
import { COMPANIONS } from "./companion/look";
import { OWN_LOOK_KEY } from "./companion/own";

const { reconnect } = vi.hoisted(() => ({ reconnect: vi.fn() }));
vi.mock("./ws", () => ({ conn: { reconnect } }));

type Route = { status: number; body?: unknown };
const routes = new Map<string, Route>();
const calls: { url: string; init?: RequestInit | undefined }[] = [];

function mockFetch() {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    const r = routes.get(`${init?.method ?? "GET"} ${url}`) ?? { status: 404 };
    return {
      status: r.status,
      json: async () => {
        if (r.body === undefined) throw new Error("no body");
        return r.body;
      },
    } as Response;
  }) as typeof fetch;
}

beforeEach(() => {
  routes.clear();
  calls.length = 0;
  reconnect.mockClear();
  auth.reset();
  mockFetch();
  delete window.google;
  document.head.querySelectorAll("script").forEach((s) => s.remove());
});
afterEach(() => { vi.restoreAllMocks(); });

describe("firstName / nonce", () => {
  it("takes the first word, capped at 20 characters", () => {
    expect(firstName("Jerry Yu")).toBe("Jerry");
    expect(firstName("  Yu ")).toBe("Yu");
    expect(firstName("")).toBe("");
    expect(firstName(null)).toBe("");
    expect(firstName("x".repeat(40))).toHaveLength(20);
  });
  it("nonces are 32 hex chars and differ", () => {
    const a = newNonce(), b = newNonce();
    expect(a).toMatch(/^[0-9a-f]{32}$/);
    expect(a).not.toBe(b);
  });
});

describe("the API wrappers", () => {
  it("config: null on 200-null, on 404 and on a bodyless answer", async () => {
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: "cid" } });
    expect(await fetchAuthConfig()).toEqual({ google_client_id: "cid" });
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: null } });
    expect(await fetchAuthConfig()).toEqual({ google_client_id: null });
    routes.delete("GET /api/auth/config");
    expect(await fetchAuthConfig()).toEqual({ google_client_id: null });
  });
  it("me: the user on 200, null on 401; the cookie rides same-origin", async () => {
    routes.set("GET /api/me", { status: 401, body: { detail: "Not signed in." } });
    expect(await fetchMe()).toBeNull();
    routes.set("GET /api/me", { status: 200, body: { name: "Jerry Yu", email: "j@x", picture: null } });
    // an older server (no display-name fields, no round count) still yields a complete user
    expect(await fetchMe()).toEqual({
      name: "Jerry Yu", email: "j@x", picture: null, display_name: null, name_shown: "Jerry",
      rounds_played: null,
    });
    routes.set("GET /api/me", { status: 200, body: {
      name: "Jerry Yu", email: "j@x", picture: null, display_name: "Cap", name_shown: "Cap", rounds_played: 12 } });
    expect(await fetchMe()).toMatchObject({ display_name: "Cap", name_shown: "Cap", rounds_played: 12 });
    expect(calls.every((c) => c.init?.credentials === "same-origin")).toBe(true);
  });
  it("login posts JSON with the credential and nonce; a refusal says sign-in failed, never the provider's reason", async () => {
    routes.set("POST /api/auth/google", { status: 200, body: {
      name: "J", email: "j@x", picture: "p", display_name: null, name_shown: "J", rounds_played: 0 } });
    expect(await loginWithGoogle("tok", "n1")).toEqual({
      name: "J", email: "j@x", picture: "p", display_name: null, name_shown: "J", rounds_played: 0 });
    const post = calls.find((c) => c.init?.method === "POST")!;
    expect(JSON.parse(post.init!.body as string)).toEqual({ credential: "tok", nonce: "n1" });
    expect((post.init!.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    routes.set("POST /api/auth/google", { status: 401, body: { detail: "Sign-in rejected (bad_audience)." } });
    const refused = await loginWithGoogle("tok", "n1").then(() => null, (e: Error) => e.message);
    expect(refused).toBe("Sign-in failed. Try again.");
    expect(refused).not.toMatch(/bad_audience|rejected/);
    routes.set("POST /api/auth/google", { status: 429, body: { detail: "Too many sign-in attempts; try again in a minute." } });
    await expect(loginWithGoogle("tok", "n1")).rejects.toThrow("Too many requests; wait a minute.");
    routes.set("POST /api/auth/google", { status: 404 });
    await expect(loginWithGoogle("tok", "n1")).rejects.toThrow("Sign-in failed. Try again.");
  });
  it("Apple login posts the token, raw nonce, code and first-sign-in name; a refusal throws", async () => {
    routes.set("POST /api/auth/apple", { status: 200, body: {
      name: "Ann Lee", email: "r@privaterelay.appleid.com", picture: null, display_name: null, name_shown: "Ann" } });
    const user = await loginWithApple({
      identityToken: "apple.jwt", nonce: "raw-n", authorizationCode: "code-1", givenName: "Ann", familyName: "Lee",
    });
    expect(user.name_shown).toBe("Ann");
    const post = calls.find((c) => c.url === "/api/auth/apple")!;
    expect(post.init?.credentials).toBe("same-origin");
    expect(JSON.parse(post.init!.body as string)).toEqual({
      identity_token: "apple.jwt", nonce: "raw-n", authorization_code: "code-1", given_name: "Ann", family_name: "Lee",
    });
    routes.set("POST /api/auth/apple", { status: 401, body: { detail: "Sign-in rejected (nonce)." } });
    await expect(loginWithApple({
      identityToken: "t", nonce: "n", authorizationCode: null, givenName: null, familyName: null,
    })).rejects.toThrow("Sign-in failed. Try again.");
  });
  it("sha256Hex is the lowercase hex digest", async () => {
    expect(await sha256Hex("abc")).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });
});

describe("display names", () => {
  it("checkDisplayName mirrors the server's rules", () => {
    expect(checkDisplayName("  Jerry   Yu ")).toEqual({ ok: true, value: "Jerry Yu" });
    expect(checkDisplayName("小明")).toEqual({ ok: true, value: "小明" });
    expect(checkDisplayName("Robot")).toEqual({ ok: true, value: "Robot" });
    const reason = (s: string) => { const c = checkDisplayName(s); return c.ok ? "ok" : c.reason; };
    expect(reason("")).toBe("empty");
    expect(reason("   ")).toBe("empty");
    expect(reason("x".repeat(21))).toBe("too_long");
    expect(reason("a\nb")).toBe("control_chars");
    expect(reason("a\tb")).toBe("control_chars");
    expect(reason("Bot 1")).toBe("reserved");
    expect(reason("BOT")).toBe("reserved");
    expect(reason("System")).toBe("reserved");
    expect(reason("admin")).toBe("reserved");
    expect(reason("dealer")).toBe("reserved");
    const c = checkDisplayName("Bot 1");
    expect(!c.ok && c.message).toContain("reserved");
  });
  it("effectiveName prefers name_shown, then the first name", () => {
    expect(effectiveName(null)).toBe("");
    expect(effectiveName({ name: "Jerry Yu", email: "", picture: null, display_name: "Cap", name_shown: "Cap" })).toBe("Cap");
    expect(effectiveName({ name: "Jerry Yu", email: "", picture: null, display_name: null, name_shown: "" })).toBe("Jerry");
  });
  it("updateDisplayName PATCHes JSON; a 400 rejects with the reason's message; updated() notifies", async () => {
    const user = { name: "Jerry Yu", email: "j@x", picture: null, display_name: "Cap", name_shown: "Cap", rounds_played: 5 };
    routes.set("PATCH /api/me", { status: 200, body: user });
    expect(await updateDisplayName("Cap")).toEqual(user);
    const patch = calls.find((c) => c.init?.method === "PATCH")!;
    expect(JSON.parse(patch.init!.body as string)).toEqual({ display_name: "Cap" });
    expect(patch.init?.credentials).toBe("same-origin");
    routes.set("PATCH /api/me", { status: 400, body: { detail: "reserved" } });
    const err = await updateDisplayName("Bot 1").catch((e: Error) => e);
    expect(err).toBeInstanceOf(NameRejected);
    expect((err as NameRejected).reason).toBe("reserved");
    expect((err as Error).message).toContain("reserved");
    routes.set("PATCH /api/me", { status: 401 });
    await expect(updateDisplayName("X")).rejects.toThrow("Could not save the name.");
    // clearing sends null
    routes.set("PATCH /api/me", { status: 200, body: { ...user, display_name: null, name_shown: "Jerry" } });
    await updateDisplayName(null);
    const last = calls.filter((c) => c.init?.method === "PATCH").at(-1)!;
    expect(JSON.parse(last.init!.body as string)).toEqual({ display_name: null });

    const seen: (string | null)[] = [];
    auth.signedIn({ ...user, display_name: null, name_shown: "Jerry" });
    const unsub = auth.subscribe((s) => seen.push(s.user?.name_shown ?? null));
    auth.updated(user);
    expect(seen).toEqual(["Jerry", "Cap"]);
    unsub();
  });
});

describe("a write with no connection", () => {
  const apple = { identityToken: "t", nonce: "n", authorizationCode: null, givenName: null, familyName: null };
  const SAVE = { en: "Could not save: no connection.", "zh-Hans": "保存失败：没有网络。", "zh-Hant": "儲存失敗：沒有網路。" };
  const SIGN_IN = { en: "No connection. Try again when you're online.", "zh-Hans": "没有网络，连上后再试。", "zh-Hant": "沒有網路，連上後再試。" };
  afterEach(() => { setLanguageChoice("en"); });

  it.each(["en", "zh-Hans", "zh-Hant"] as const)("says so in the page's language, not in the browser's words (%s)", async (lang) => {
    setLanguageChoice(lang);
    globalThis.fetch = vi.fn(async () => { throw new TypeError("Load failed"); }) as typeof fetch;
    auth.signedIn({ name: "A", email: "a@x", picture: null, display_name: null, name_shown: "A" });
    const put = async (change: Parameters<typeof putLook>[1]) => {
      const sent = holdAccount().now((as) => putLook(as, change));
      return sent.sent ? sent.value : null;
    };
    await expect(put({ board: "koi" })).rejects.toThrow(SAVE[lang]);
    await expect(put({ look: "bun/plain" })).rejects.toThrow(SAVE[lang]);
    await expect(updateDisplayName("Cap")).rejects.toThrow(SAVE[lang]);
    await expect(loginWithGoogle("cred", "n")).rejects.toThrow(SIGN_IN[lang]);
    await expect(loginWithApple(apple)).rejects.toThrow(SIGN_IN[lang]);
  });
});

describe("the auth store", () => {
  it("feature off: status 'off', no /api/me call, no GIS script", async () => {
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: null } });
    await auth.init();
    expect(auth.state).toEqual({ status: "off", clientId: null, user: null });
    expect(calls.map((c) => c.url)).toEqual(["/api/auth/config"]);
    expect(document.head.querySelector("script[src*='gsi/client']")).toBeNull();
  });
  it("a server without the endpoint (older deploy) reads as off", async () => {
    await auth.init();
    expect(auth.state.status).toBe("off");
  });
  it("a 5xx from the config reads as error, not off", async () => {
    routes.set("GET /api/auth/config", { status: 503 });
    await auth.init();
    expect(auth.state).toEqual({ status: "error", clientId: null, user: null });
  });
  it("no connection to the config reads as error, not off", async () => {
    globalThis.fetch = vi.fn(async () => { throw new TypeError("Failed to fetch"); }) as typeof fetch;
    await auth.init();
    expect(auth.state.status).toBe("error");
  });
  it("a failed read is asked again by the next init, which reaches out", async () => {
    routes.set("GET /api/auth/config", { status: 503 });
    await auth.init();
    expect(auth.state.status).toBe("error");
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: "cid" } });
    routes.set("GET /api/me", { status: 401 });
    await auth.init();
    expect(auth.state).toEqual({ status: "out", clientId: "cid", user: null });
    // once answered, init is idempotent again
    const n = calls.length;
    await auth.init();
    expect(calls.length).toBe(n);
  });
  it("feature on, signed out, then a sign-in and a sign-out", async () => {
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: "cid" } });
    routes.set("GET /api/me", { status: 401 });
    const seen: string[] = [];
    const unsub = auth.subscribe((s) => seen.push(s.status));
    await auth.init();
    expect(auth.state).toEqual({ status: "out", clientId: "cid", user: null });
    auth.signedIn({ name: "Jerry Yu", email: "j@x", picture: null, display_name: null, name_shown: "Jerry" });
    expect(auth.state.status).toBe("in");
    // the open socket carried the guest handshake: it is replaced, for the
    // new identity rather than a failed link
    expect(reconnect).toHaveBeenCalledTimes(1);
    expect(reconnect).toHaveBeenLastCalledWith("identity");
    routes.set("POST /api/auth/logout", { status: 200, body: { ok: true } });
    await auth.signOut();
    expect(auth.state).toEqual({ status: "out", clientId: "cid", user: null });
    expect(reconnect).toHaveBeenCalledTimes(2);   // and again, so the seat drops the account
    expect(reconnect).toHaveBeenLastCalledWith("identity");
    expect(seen).toEqual(["loading", "out", "in", "out"]);
    unsub();
    await auth.init();                       // idempotent
    expect(calls.filter((c) => c.url === "/api/auth/config")).toHaveLength(1);
  });
  it("feature on with a live cookie: signed in from the first paint", async () => {
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: "cid" } });
    routes.set("GET /api/me", { status: 200, body: { name: "Jerry Yu", email: "j@x", picture: "p" } });
    await auth.init();
    expect(auth.state.status).toBe("in");
    expect(auth.state.user?.name).toBe("Jerry Yu");
  });
});

describe("sign-out honesty (Codex review1155 P2)", () => {
  it("does not report signed out when revocation failed with a 500", async () => {
    auth.signedIn({ name: "Jerry", email: "j@example.test", picture: null, display_name: null, name_shown: "Jerry" });
    reconnect.mockClear();
    routes.set("POST /api/auth/logout", { status: 500, body: { detail: "database unavailable" } });
    await expect(auth.signOut()).rejects.toThrow("Sign-out failed. Try again.");
    expect(auth.state.status).toBe("in");
    expect(auth.state.user?.name).toBe("Jerry");
    expect(reconnect).not.toHaveBeenCalled();
    // a retry that succeeds completes the sign-out
    routes.set("POST /api/auth/logout", { status: 200, body: { ok: true } });
    await auth.signOut();
    expect(auth.state.status).toBe("out");
    expect(reconnect).toHaveBeenCalledTimes(1);
  });
  it("a network failure keeps the signed-in state and names the retry", async () => {
    auth.signedIn({ name: "Jerry", email: "j@example.test", picture: null, display_name: null, name_shown: "Jerry" });
    reconnect.mockClear();
    globalThis.fetch = vi.fn(async () => { throw new TypeError("Failed to fetch"); }) as typeof fetch;
    await expect(auth.signOut()).rejects.toThrow("no connection");
    await expect(logout()).rejects.toThrow("Try again");
    expect(auth.state.status).toBe("in");
    expect(reconnect).not.toHaveBeenCalled();
  });
});

describe("loadGis", () => {
  it("injects the script once and resolves with window.google.accounts.id", async () => {
    const p1 = loadGis();
    const p2 = loadGis();
    const scripts = document.head.querySelectorAll("script[src='https://accounts.google.com/gsi/client']");
    expect(scripts).toHaveLength(1);
    const fake = { initialize: vi.fn(), renderButton: vi.fn(), disableAutoSelect: vi.fn() };
    window.google = { accounts: { id: fake } };
    (scripts[0] as HTMLScriptElement).onload!(new Event("load"));
    expect(await p1).toBe(fake);
    expect(await p2).toBe(fake);
    expect(await loadGis()).toBe(fake);      // already present: no second script
    expect(document.head.querySelectorAll("script")).toHaveLength(1);
  });
  it("a failed load rejects and can be retried", async () => {
    const p = loadGis();
    const script = document.head.querySelector("script")!;
    script.onerror!(new Event("error"));
    await expect(p).rejects.toThrow("Could not load");
    expect(document.head.querySelectorAll("script")).toHaveLength(0);
    void loadGis();
    expect(document.head.querySelectorAll("script")).toHaveLength(1);
  });
});

describe("the look kept for the device's own tables", () => {
  const BUN = "bun/" + COMPANIONS.bun[1];
  const CHICK = "chick/" + COMPANIONS.chick[0];
  const jerry = (look: string) => ({ name: "Jerry", email: "j@x", picture: null, display_name: null, name_shown: "Jerry", look });
  const kept = () => localStorage.getItem(OWN_LOOK_KEY);
  beforeEach(() => localStorage.removeItem(OWN_LOOK_KEY));

  it("keeps a confirmed account's look; an /api/me 503 after a good config keeps it, a 401 clears it", async () => {
    routes.set("GET /api/auth/config", { status: 200, body: { google_client_id: "cid" } });
    routes.set("GET /api/me", { status: 200, body: jerry(BUN) });
    await auth.init();
    expect(kept()).toBe(BUN);
    auth.reset();
    routes.set("GET /api/me", { status: 503 });
    await auth.init();
    expect([auth.state.status, auth.state.accountUnread]).toEqual(["out", true]);
    expect(kept()).toBe(BUN);
    // no connection at all is no answer either
    auth.reset();
    globalThis.fetch = vi.fn(async () => { throw new TypeError("Failed to fetch"); }) as typeof fetch;
    await auth.init();
    expect(auth.state.status).toBe("error");
    expect(kept()).toBe(BUN);
    // a session the server says has no account: the guest's look from now on
    auth.reset();
    mockFetch();
    routes.set("GET /api/me", { status: 401, body: { detail: "Not signed in." } });
    await auth.init();
    expect([auth.state.status, auth.state.accountUnread]).toEqual(["out", undefined]);
    expect(kept()).toBeNull();
  });

  it("a stale signed-in tab writes nothing back after another tab's sign-out, on a heartbeat or otherwise", () => {
    auth.signedIn(jerry(BUN));
    expect(kept()).toBe(BUN);
    // another tab of this origin signed out: the shared storage was cleared
    localStorage.removeItem(OWN_LOOK_KEY);
    auth.setCollection(true);
    auth.setCollection(false);
    expect(kept()).toBeNull();
    // an equip the server confirmed is a confirmed look, and is kept
    auth.updated(jerry(CHICK));
    expect(kept()).toBe(CHICK);
  });

  it("clears only on a confirmed sign-out", async () => {
    auth.signedIn(jerry(BUN));
    routes.set("POST /api/auth/logout", { status: 500, body: { detail: "database unavailable" } });
    await expect(auth.signOut()).rejects.toThrow();
    expect(kept()).toBe(BUN);
    routes.set("POST /api/auth/logout", { status: 200, body: { ok: true } });
    await auth.signOut();
    expect(kept()).toBeNull();
  });
});
