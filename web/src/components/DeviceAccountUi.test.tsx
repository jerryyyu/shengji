// The app's own account on screen: the chip (name, rating, pencil), the
// identity sheet with its one line "On this iPhone only", Me with no Sign out,
// and the one confirm when a sign-in's identity already has an account. The
// website draws none of it.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState } from "../auth";

const { authState, signOut, deleted, updated, signedIn, loginWithGoogle } = vi.hoisted(() => ({
  authState: { current: { status: "loading", clientId: null, user: null } as AuthState },
  signOut: vi.fn(() => Promise.resolve()),
  deleted: vi.fn(),
  updated: vi.fn(),
  signedIn: vi.fn(),
  loginWithGoogle: vi.fn(),
}));
vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));
vi.mock("../auth", async (importOriginal) => {
  const real = await importOriginal<typeof import("../auth")>();
  return { ...real, loginWithGoogle, useAuth: () => authState.current,
           auth: { signOut, deleted, updated, signedIn, get state() { return authState.current; } } };
});

import { AccountExists } from "../auth";
import MePage from "./MePage";
import AccountChip from "./AccountChip";
import { IdentitySheet } from "./GuestChip";
import Leaderboard from "./Leaderboard";
import Lobby from "./Lobby";
import HowTo from "../howto/HowTo";
import { setOffline } from "../offlineMode";
import { beforeOnlineSetup } from "../deviceAccount";
import { forgetHomeSession } from "../home/session";
import { guestName } from "../guestName";
import { setLanguageChoice } from "../i18n";
import { resetNativeForTests } from "../native";
import { resetNativeAuthForTests } from "../nativeAuth";
import { telemetry } from "../telemetry";

const DEVICE = { name: "Gentle Tractor", email: "", picture: null, display_name: "Gentle Tractor",
                 name_shown: "Gentle Tractor", rounds_played: 12, linked: false };
const STATS = { name: "Gentle Tractor", rating: 962, rank: 7, rounds: 12, provisional: true, levels_per_round: 0.31,
                won_pct: 58, defender_won_pct: 61, attacker_won_pct: 54, best_streak: 7, games_won: 1,
                week_delta: -38, history: [1000, 962], visible: true, recent_games: [] };

/** Under the name: what a signed-in player's header says of the same stats. */
const LINE = "962 · #7 all time · ▼ 38 this week";

let STATS_BODY: typeof STATS & { day_streak?: number } = STATS;

beforeAll(() => {
  class SilentAudioContext { state = "running"; currentTime = 0; async resume() {} }
  (window as unknown as { AudioContext: unknown }).AudioContext = SilentAudioContext;
});

let calls: { url: string; method: string; body?: unknown }[];
let patch: { status: number; body: unknown };

function iosShell(withGoogle = false, idiom = "phone", keychain = false) {
  const shell = { ShengjiShell: { idiom: vi.fn(() => Promise.resolve({ idiom })) } };
  const Plugins: Record<string, unknown> = withGoogle ? {
    ...shell,
    SocialLogin: {
      initialize: vi.fn(() => Promise.resolve()),
      login: vi.fn(() => Promise.resolve({ provider: "google", result: { idToken: "jwt.tok" } })),
      logout: vi.fn(),
    },
  } : { ...shell };
  if (keychain) Plugins.ShengjiKeychain = { get: vi.fn(() => Promise.resolve({ value: null })) };
  (window as unknown as { Capacitor: unknown }).Capacitor = {
    isNativePlatform: () => true,
    getPlatform: () => "ios",
    isPluginAvailable: (name: string) => name in Plugins,
    Plugins,
  };
}

beforeEach(() => {
  forgetHomeSession();
  guestName.reset();
  calls = [];
  STATS_BODY = STATS;
  patch = { status: 200, body: { ...DEVICE, display_name: "Brave Kite", name_shown: "Brave Kite" } };
  for (const f of [signOut, deleted, updated, signedIn, loginWithGoogle]) f.mockReset();
  signOut.mockImplementation(() => Promise.resolve());
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (method === "DELETE" && url === "/api/me") return { status: 204, json: async () => { throw new Error("no body"); } } as unknown as Response;
    if (method === "PATCH" && url === "/api/me") return { status: patch.status, json: async () => patch.body } as Response;
    const body = url === "/api/me/stats" ? STATS_BODY : url.startsWith("/api/me/games?") ? { games: [], next_before: null } : null;
    return { status: body ? 200 : 404, json: async () => body ?? {} } as Response;
  }) as typeof fetch;
  authState.current = { status: "in", clientId: "cid", user: DEVICE };
});

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
afterEach(() => {
  setLanguageChoice("system");
  act(() => root.unmount());
  host.remove();
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  resetNativeForTests();
  resetNativeAuthForTests();
  window.history.replaceState(null, "", "/");
});

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
async function render(node: React.ReactNode) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => { root.render(<>{node}<IdentitySheet /></>); });
  await settle();
}
const rowLabels = () => [...host.querySelectorAll(".grp-row .grp-label")].map((e) => e.textContent);
const rowNamed = (label: string) =>
  [...host.querySelectorAll<HTMLElement>(".grp-row")].find((r) => r.querySelector(".grp-label")?.textContent === label)!;
const sheet = () => document.querySelector(".identity-sheet");

describe("the chip", () => {
  it("in the app: the name, the rating and a pencil; a tap opens the identity sheet", async () => {
    iosShell();
    await render(<AccountChip user={DEVICE} />);
    const chip = host.querySelector<HTMLButtonElement>(".account-pill")!;
    expect(chip.className).toContain("device-pill");
    expect(chip.querySelector(".account-pill-name")?.textContent).toBe("Gentle Tractor");
    expect(chip.querySelector(".account-pill-rating")?.textContent).toBe("962");
    expect(chip.querySelector(".guest-pill-edit")).not.toBeNull();
    expect(chip.getAttribute("aria-label")).toBe("Gentle Tractor, rating 962, edit name");
    act(() => chip.click());
    expect(sheet()).not.toBeNull();
    expect(window.location.hash).toBe("");
  });

  it("the wide top bar's chip has no pencil", async () => {
    iosShell();
    await render(<AccountChip user={DEVICE} compact />);
    expect(host.querySelector(".guest-pill-edit")).toBeNull();
  });

  it("on the website the same account's chip is the signed-in chip, opening Me", async () => {
    await render(<AccountChip user={DEVICE} />);
    const chip = host.querySelector<HTMLButtonElement>(".account-pill")!;
    expect(chip.className).not.toContain("device-pill");
    expect(chip.querySelector(".guest-pill-edit")).toBeNull();
    act(() => chip.click());
    expect(window.location.hash).toBe("#/me");
    expect(sheet()).toBeNull();
  });
});

describe("the identity sheet", () => {
  it("shows the name, the one line 'On this iPhone only', the sign-in and Done", async () => {
    iosShell(true);
    await render(null);
    act(() => guestName.open());
    await settle();
    const s = sheet()!;
    expect(s.querySelector("input")?.value).toBe("Gentle Tractor");
    expect(s.querySelector(".identity-status")?.textContent).toBe("On this iPhone only");
    expect(s.querySelectorAll(".identity-status")).toHaveLength(1);
    expect(s.querySelector("[data-testid='google-signin']")).not.toBeNull();
    expect(s.querySelector(".identity-terms")?.textContent).toBe("By signing in you agree to the Terms of use.");
    expect(s.querySelector(".btn.secondary")?.textContent).toBe("Done");
  });

  it("Done saves the edited name on the account and closes", async () => {
    iosShell();
    await render(null);
    act(() => guestName.open());
    const input = sheet()!.querySelector("input")!;
    act(() => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      set.call(input, "Brave Kite");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { sheet()!.querySelector<HTMLButtonElement>(".btn.secondary")!.click(); });
    await settle();
    expect(calls.filter((c) => c.method === "PATCH")).toEqual([{ url: "/api/me", method: "PATCH", body: { display_name: "Brave Kite" } }]);
    expect(updated).toHaveBeenCalledWith(expect.objectContaining({ name_shown: "Brave Kite" }));
    expect(sheet()).toBeNull();
  });

  it("a name another account shows is refused in the sheet: 'That name is taken.'", async () => {
    iosShell();
    patch = { status: 400, body: { detail: "taken" } };
    await render(null);
    act(() => guestName.open());
    const input = sheet()!.querySelector("input")!;
    act(() => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      set.call(input, "Mei");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { sheet()!.querySelector<HTMLButtonElement>(".btn.secondary")!.click(); });
    await settle();
    expect(sheet()?.querySelector("[role='alert']")?.textContent).toBe("That name is taken.");
    expect(updated).not.toHaveBeenCalled();
  });

  it("on an iPad the sheet and Me both say 'On this iPad only'", async () => {
    iosShell(false, "pad");
    await render(<MePage section="stats" />);
    await settle();
    expect(here()).toEqual(["On this iPad only"]);
    act(() => guestName.open());
    await settle();
    expect(sheet()?.querySelector(".identity-status")?.textContent).toBe("On this iPad only");
  });

  it("on the website a signed-in account never sees the sheet", async () => {
    await render(null);
    act(() => guestName.open());
    await settle();
    expect(sheet()).toBeNull();
  });
});

/** Under Me's Sign in: where the account lives. */
const here = () => [...host.querySelectorAll(".me-signin + .me-here")].map((e) => e.textContent);
const signInButton = () => host.querySelector<HTMLButtonElement>(".me-signin");

describe("Me", () => {
  it("in the app: the rating, rank and week, 'On this iPhone only' under Sign in, Stats and Games, the name row, the switch and Delete account, no Sign out", async () => {
    iosShell();
    await render(<MePage section="stats" />);
    expect(host.querySelector(".me-name")?.textContent).toBe("Gentle Tractor");
    expect(host.querySelector(".me-sub")?.textContent).toBe(LINE);
    expect(here()).toEqual(["On this iPhone only"]);
    expect([...host.querySelectorAll(".segmented-btn")].map((b) => b.textContent)).toEqual(["Stats", "Games"]);
    expect(host.querySelectorAll(".me-tile")).toHaveLength(3);
    const labels = rowLabels();
    expect(labels.slice(labels.indexOf("How to play") + 1)).toEqual(["Gentle Tractor", "Show me on the leaderboard",
      "Privacy policy", "Terms of use", "Support", "Delete account"]);
    expect(labels).not.toContain("Sign out");
    expect(labels).not.toContain("Edit name");
    act(() => rowNamed("Gentle Tractor").click());
    expect(sheet()).not.toBeNull();
  });

  it("in the app a signed-in device account sees the server's day streak after its name, over the rating line", async () => {
    iosShell();
    STATS_BODY = { ...STATS, day_streak: 6 };
    await render(<MePage section="stats" />);
    const line = host.querySelector(".me-name-line")!;
    expect([...line.children].map((c) => [c.className, c.textContent]))
      .toEqual([["me-name", "Gentle Tractor"], ["streak-chip", "🔥6"]]);
    expect(host.querySelector(".me-sub")?.textContent).toBe(LINE);
  });

  it("Sign in opens the same identity sheet at its sign-in buttons, with no keyboard", async () => {
    iosShell(true);
    const opens = vi.spyOn(telemetry, "signinOpen");
    await render(<MePage section="stats" />);
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const focused = vi.spyOn(HTMLInputElement.prototype, "focus");
    act(() => signInButton()!.click());
    await settle();
    const s = sheet()!;
    expect(document.querySelectorAll(".identity-sheet")).toHaveLength(1);
    expect(s.querySelector("[data-testid='google-signin']")).not.toBeNull();
    expect(focused).not.toHaveBeenCalled();
    focused.mockRestore();
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect(scrolled.mock.instances[0]).toBe(s.querySelector(".identity-signin"));
    expect(opens).toHaveBeenCalledWith("me_signin");
    opens.mockRestore();
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("the name row still opens the sheet at the name field", async () => {
    iosShell(true);
    await render(<MePage section="stats" />);
    const focused = vi.spyOn(HTMLInputElement.prototype, "focus");
    act(() => rowNamed("Gentle Tractor").click());
    await settle();
    expect(focused.mock.instances).toContain(sheet()!.querySelector("input"));
    focused.mockRestore();
  });

  it("no Sign in without the sign-in config (the sheet would have no buttons)", async () => {
    iosShell();
    authState.current = { status: "in", clientId: null, user: DEVICE };
    await render(<MePage section="stats" />);
    expect(rowLabels()).toContain("Gentle Tractor");
    expect(signInButton()).toBeNull();
  });

  it.each([["en", "Sign in"], ["zh-Hans", "登录"], ["zh-Hant", "登入"]] as const)("one Sign in under the name and above the numbers for whoever has not signed in (%s)", async (lang, label) => {
    iosShell();
    setLanguageChoice(lang);
    const out: AuthState = { status: "out", clientId: "cid", user: null };
    const whole = { ...DEVICE, email: "g@x", linked: true };
    for (const [state, shown] of [[out, true], [authState.current, true], [{ ...out, clientId: null, status: "off" }, false],
      [{ ...authState.current, user: whole }, false]] as [AuthState, boolean][]) {
      authState.current = state;
      await render(<MePage section="stats" />);
      expect([...host.querySelectorAll("button")].filter((b) => b.textContent === label)).toEqual(shown ? [signInButton()] : []);
      if (shown) {
        const order = [...host.querySelectorAll(".me-who, .me-signin, .me-tiles")].map((e) => e.classList[0]);
        expect(order).toEqual(["me-who", "btn", "me-tiles"]);
      }
      act(() => root.unmount());
      host.remove();
    }
    await render(<MePage section="stats" />);
  });

  it("Delete account deletes after the confirm and forgets the account", async () => {
    iosShell();
    await render(<MePage section="stats" />);
    act(() => rowNamed("Delete account").click());
    await act(async () => {
      host.querySelector<HTMLButtonElement>(".me-delete-yes")!.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([{ url: "/api/me", method: "DELETE", body: undefined }]);
    expect(deleted).toHaveBeenCalledTimes(1);
  });

  it("a linked account in the app keeps Edit name and Sign out", async () => {
    iosShell();
    authState.current = { status: "in", clientId: "cid", user: { ...DEVICE, email: "g@x", linked: true } };
    await render(<MePage section="stats" />);
    expect(rowLabels()).toContain("Sign out");
    expect(rowLabels()).toContain("Edit name");
    expect(signInButton()).toBeNull();
    expect(host.querySelector(".me-sub")?.textContent).toBe(LINE);
    expect(here()).toEqual([]);
  });

  it("before the first Play the app shows the name alone, and the website says Guest", async () => {
    const pending: AuthState = { status: "out", clientId: "cid", user: null, deviceAccounts: true };
    authState.current = pending;
    await render(<MePage section="stats" />);
    expect(host.querySelector(".me-sub")?.textContent).toBe("Guest");
    expect(here()).toEqual([]);
    act(() => root.unmount());
    host.remove();
    iosShell();
    await render(<MePage section="stats" />);
    expect(host.querySelector(".me-name")?.textContent).toBeTruthy();
    expect(host.querySelector(".me-sub")).toBeNull();
    expect(signInButton()).not.toBeNull();
    expect(here()).toEqual([]);
  });

  it("opened with no network it is a guest's, settings and all, until the page is online and asks", async () => {
    authState.current = { status: "loading", clientId: null, user: null };
    await render(<MePage section="stats" />);
    expect(host.querySelector(".lb-note")?.textContent).toBe("Loading…");
    act(() => setOffline(true));
    try {
      expect(host.querySelector(".lb-note")).toBeNull();
      expect(rowLabels()).toEqual(expect.arrayContaining(["Coach", "Sound", "Language", "How to play", "Support"]));
      expect(signInButton()).toBeNull();
    } finally {
      act(() => setOffline(false));
    }
  });
});

describe("who is told to sign in to be ranked", () => {
  const out: AuthState = { status: "out", clientId: "cid", user: null };
  const said = async (state: AuthState) => {
    authState.current = state;
    await render(<><Leaderboard /><HowTo route={{ step: 10 }} game={null} onPractice={null} /></>);
    return { row: host.querySelector(".lb-signin")?.textContent ?? null, howto: host.querySelector(".howto-caption")!.textContent! };
  };
  const RATED = "The top bar keeps the games score. A full Ranked round counts toward your rating; Casual rounds don't.";

  it("a website guest is, on the Leaderboard and at How to play's end", async () => {
    const { row, howto } = await said(out);
    expect(row).toBe("Sign in to be ranked");
    expect(howto).toContain("Signed in, a full Ranked round counts");
  });

  it.each<[string, AuthState]>([
    ["the app before its first Play", { ...out, deviceAccounts: true }],
    ["the app's own account", { status: "in", clientId: "cid", user: DEVICE }],
  ])("%s is not", async (_, state) => {
    iosShell(false, "phone", true);
    expect(await said(state)).toEqual({ row: null, howto: RATED });
  });

  it("the app with the account service down is promised no rating, and its Join goes at once as a guest", async () => {
    iosShell(false, "phone", true);
    const { row, howto } = await said({ status: "error", clientId: null, user: null });
    expect(row).toBeNull();
    expect(howto).toContain("Signed in, a full Ranked round counts");
    const join = vi.fn();
    beforeOnlineSetup(join);
    expect(join).toHaveBeenCalledTimes(1);
    expect(calls.filter((c) => c.url === "/api/auth/device")).toEqual([]);
    expect(authState.current.user).toBeNull();
  });

  it("an app that can make no account is told as the website is", async () => {
    iosShell();
    expect((await said(out)).row).toBe("Sign in to be ranked");
  });
});

describe("a guest's Sign in to buy", () => {
  it("opens the guest sheet at its sign-in buttons, with no keyboard; the chip still opens it at the name", async () => {
    iosShell(true);
    authState.current = { status: "out", clientId: "cid", user: null };
    await render(null);
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const focused = vi.spyOn(HTMLInputElement.prototype, "focus");
    try {
      act(() => guestName.open("shop"));
      await settle();
      const s = sheet()!;
      expect(s.textContent).toMatch(/^Sign in/);
      expect(s.querySelector("[data-testid='google-signin']")).not.toBeNull();
      expect(focused).not.toHaveBeenCalled();
      expect(document.activeElement?.tagName).not.toBe("INPUT");
      expect(scrolled).toHaveBeenCalledTimes(1);
      expect(scrolled.mock.instances[0]).toBe(s.querySelector(".identity-signin"));
      act(() => guestName.close());
      await settle();
      act(() => guestName.open());
      await settle();
      expect(focused.mock.instances).toContain(sheet()!.querySelector("input"));
    } finally {
      focused.mockRestore();
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });
});

describe("before the first Play", () => {
  const out = (on: boolean): AuthState => ({ status: "out", clientId: "cid", user: null, ...(on ? { deviceAccounts: true as const } : {}) });

  it.each([["with device accounts on", true], ["with them off", false]])("%s, the app shows the name alone: no Guest, no unranked, no Sign in", async (_, on) => {
    iosShell();
    authState.current = out(on);
    guestName.getSnapshot();
    guestName.setName("Gentle Tractor");
    await render(<Lobby status="open" />);
    const chip = host.querySelector(".guest-pill")!;
    expect(chip.querySelector(".account-pill-name")?.textContent).toBe("Gentle Tractor");
    expect(chip.querySelector(".account-pill-rating")).toBeNull();
    expect(chip.getAttribute("aria-label")).toBe("Gentle Tractor, edit name");
    expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Play offline");
    expect(host.textContent).not.toMatch(/guest|ranked to|unranked|sign in/i);
    expect(host.querySelector(".q-find")).not.toBeNull();
  });

  it("the app's own account and a signed-in one have the same foot, with no Sign in", async () => {
    iosShell();
    for (const user of [DEVICE, { ...DEVICE, linked: true }]) {
      authState.current = { status: "in", clientId: "cid", user };
      await render(<Lobby status="open" />);
      expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Play offline");
      expect(host.querySelector(".account-pill-rating")?.textContent).toBe("962");
      expect(host.textContent).not.toMatch(/guest|unranked|sign in/i);
      if (user.linked) break;
      act(() => root.unmount());
      host.remove();
    }
  });

  it("signed in on the website the foot is How to play and Guides", async () => {
    authState.current = { status: "in", clientId: "cid", user: { ...DEVICE, linked: true } };
    await render(<Lobby status="open" />);
    expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Guides");
  });
});

describe("the linking conflict", () => {
  async function openAndSignIn() {
    iosShell(true);
    await render(null);
    act(() => guestName.open());
    await settle();
    await act(async () => { sheet()!.querySelector<HTMLButtonElement>("[data-testid='google-signin']")!.click(); });
    await settle();
  }

  it("asks once: 'Switch to Mei?', 'This device's rating is replaced.', Cancel and Switch", async () => {
    loginWithGoogle.mockRejectedValueOnce(new AccountExists("Mei"));
    await openAndSignIn();
    const dialog = document.querySelector(".switch-account-confirm")!;
    expect(dialog.getAttribute("role")).toBe("alertdialog");
    expect(dialog.querySelector("h2")?.textContent).toBe("Switch to Mei?");
    expect(dialog.querySelector("p")?.textContent).toBe("This device's rating is replaced.");
    expect([...dialog.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Cancel", "Switch"]);
    expect(dialog.className).toContain("leave-sheet-card");
    expect(signedIn).not.toHaveBeenCalled();
    expect(document.querySelector(".lobby-error")).toBeNull();
  });

  it("Switch repeats the sign-in with confirm and signs in as that account", async () => {
    const mei = { name: "Mei Chen", email: "mei@x", picture: null, display_name: "Mei", name_shown: "Mei" };
    loginWithGoogle.mockRejectedValueOnce(new AccountExists("Mei")).mockResolvedValueOnce(mei);
    await openAndSignIn();
    const nonce = loginWithGoogle.mock.calls[0][1];
    await act(async () => { document.querySelector<HTMLButtonElement>(".switch-account-yes")!.click(); });
    await settle();
    expect(loginWithGoogle.mock.calls[1]).toEqual(["jwt.tok", nonce, true]);
    expect(signedIn).toHaveBeenCalledWith(mei);
    expect(document.querySelector(".switch-account-confirm")).toBeNull();
  });

  it("Cancel keeps this device's account and asks nothing more", async () => {
    loginWithGoogle.mockRejectedValueOnce(new AccountExists("Mei"));
    await openAndSignIn();
    act(() => document.querySelector<HTMLButtonElement>(".switch-account-confirm .leave-sheet-stay")!.click());
    expect(document.querySelector(".switch-account-confirm")).toBeNull();
    expect(loginWithGoogle).toHaveBeenCalledTimes(1);
    expect(signedIn).not.toHaveBeenCalled();
  });

  it("telemetry: the confirm shown, then the switch, enums only", async () => {
    const mei = { name: "Mei Chen", email: "mei@x", picture: null, display_name: "Mei", name_shown: "Mei" };
    loginWithGoogle.mockRejectedValueOnce(new AccountExists("Mei")).mockResolvedValueOnce(mei);
    telemetry.reset();
    await openAndSignIn();
    await act(async () => { document.querySelector<HTMLButtonElement>(".switch-account-yes")!.click(); });
    await settle();
    const seen = telemetry.pending().filter((e) => e.e === "signin" || e.e === "device_account")
      .map((e) => `${e.e}:${(e as { step: string }).step}`);
    expect(seen).toEqual(["signin:provider_tap", "device_account:conflict_shown", "signin:done", "device_account:switched"]);
    expect(JSON.stringify(telemetry.pending())).not.toMatch(/Mei|mei@x|jwt\.tok|Gentle/);
    telemetry.reset();
  });

  it("telemetry: a new identity linked onto the device's account", async () => {
    loginWithGoogle.mockResolvedValueOnce({ ...DEVICE, linked: true });
    telemetry.reset();
    await openAndSignIn();
    const seen = telemetry.pending().filter((e) => e.e === "device_account").map((e) => (e as { step: string }).step);
    expect(seen).toEqual(["linked"]);
    telemetry.reset();
  });

  it("a refused Switch says why inside the confirm", async () => {
    loginWithGoogle.mockRejectedValueOnce(new AccountExists("Mei"))
      .mockRejectedValueOnce(new Error("This account is suspended. Contact support if you think this is a mistake."));
    await openAndSignIn();
    await act(async () => { document.querySelector<HTMLButtonElement>(".switch-account-yes")!.click(); });
    await settle();
    expect(document.querySelector(".switch-account-confirm")?.textContent)
      .toContain("This account is suspended.");
    expect(signedIn).not.toHaveBeenCalled();
  });
});

describe("the sheet's title", () => {
  const OUT_STATE: AuthState = { status: "out", clientId: "cid", user: null };
  const IN_STATE: AuthState = { status: "in", clientId: "cid", user: DEVICE };
  it.each([["the guest's", OUT_STATE], ["the app's own account's", IN_STATE]] as const)("%s says Sign in from every way to sign in, and Your name from the name", async (_, state) => {
    iosShell(true);
    authState.current = state;
    await render(null);
    const title = (from?: Parameters<typeof guestName.open>[0]) => {
      act(() => guestName.open(from));
      const said = document.querySelector(".identity-sheet h2, .identity-sheet [class*=title]")?.textContent;
      act(() => guestName.close());
      return said;
    };
    for (const from of ["shop", "me_signin", "collection", "leaderboard_row", "round_end", "play_line", "lapsed", "report", "moved"] as const) expect(title(from), from).toBe("Sign in");
    for (const from of ["chip", "me_row", undefined] as const) expect(title(from), String(from)).toBe("Your name");
  });
});
