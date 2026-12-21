import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthState } from "../auth";
import { NAME_ADJECTIVES, NAME_NOUNS } from "../randomName";

const { sent, authState, signOut, updated, updateDisplayName, gis, reconnects, link } = vi.hoisted(() => ({
  sent: [] as unknown[],
  link: { generation: 0, listeners: new Set<(m: unknown) => void>(), status: new Set<(s: string) => void>() },
  reconnects: { n: 0 },
  authState: { current: { status: "loading", clientId: null, user: null } as AuthState },
  signOut: vi.fn(() => Promise.resolve()),
  updated: vi.fn(),
  updateDisplayName: vi.fn(),
  gis: { initialize: vi.fn(), renderButton: vi.fn(), disableAutoSelect: vi.fn() },
}));
vi.mock("../ws", () => ({
  conn: { send: (m: unknown) => { sent.push(m); return true; },
          subscribe: (fn: (m: unknown) => void) => { link.listeners.add(fn); return () => link.listeners.delete(fn); },
          subscribeStatus: (fn: (s: string) => void) => { link.status.add(fn); return () => link.status.delete(fn); },
          get generation() { return link.generation; },
          reconnect: () => { reconnects.n += 1; } },
  getSavedName: () => localStorage.getItem("shengji.name") ?? "",
  saveName: (n: string) => localStorage.setItem("shengji.name", n),
  getResumeToken: () => null,
  getSavedRoom: () => null,
  clearSavedRoom: () => {},
  reconnect: () => {},
}));

vi.mock("../auth", async (importOriginal) => {
  const real = await importOriginal<typeof import("../auth")>();
  return {
    ...real,
    useAuth: () => authState.current,
    loadGis: () => Promise.resolve(gis),
    updateDisplayName,
    auth: { signOut, signedIn: vi.fn(), init: vi.fn(), updated },
  };
});

import Lobby, { STALL_MS } from "./Lobby";
import { IdentitySheet } from "./GuestChip";
import { offlineGame } from "./offlineGame";
import { queue } from "../queue/store";
import { codes } from "../codeJoin";
import { guestName } from "../guestName";
import { clearToast, currentToast } from "../toast";
import { telemetry } from "../telemetry";
import { setLanguageChoice } from "../i18n";
import { resetNearbyGateForTests, setNearbyGateForTests } from "../nearbyGate";
import { nearbyJoin } from "../nearbyJoin";

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

async function render() {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(<><Lobby status="open" /><IdentitySheet /></>));
}
const NAME_FIELD = ".q-layer:not(.q-out) input[autocomplete='nickname']";
/** A guest's name field, in the editor their chip opens (opened here when
 *  shut); null for an account, which has no chip to open it. */
const nameInput = () => {
  const open = host.querySelector<HTMLInputElement>(NAME_FIELD);
  if (open) return open;
  const chip = host.querySelector<HTMLButtonElement>(".guest-pill");
  if (chip) act(() => chip.click());
  return host.querySelector<HTMLInputElement>(NAME_FIELD)!;
};

beforeEach(() => {
  sent.length = 0;
  queue.reset();
  codes.reset();
  localStorage.clear();
  guestName.reset();
  gis.initialize.mockClear();
  gis.renderButton.mockClear();
  signOut.mockClear();
  updated.mockClear();
  updateDisplayName.mockReset();
});
const JERRY = { name: "Jerry Yu", email: "jerry@example.com", picture: "https://img/j.png",
                display_name: null, name_shown: "Jerry" };
const saveRow = () => host.querySelector<HTMLInputElement>(".save-name-row input[type='checkbox']");
function type(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
/** The server answers the outstanding start (here with an error), so the
 *  next start may go; a Join panel left open is closed (Not now). */
const answered = () => act(() => {
  for (const fn of [...link.listeners]) fn({ type: "error", code: "x", message: "x" });
  codes.cancel();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  clearToast();
});

describe("the lobby with sign-in OFF", () => {
  it("renders no Google button, no account chip, and the guest controls", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    await render();
    expect(host.querySelector(".google-signin")).toBeNull();
    expect(host.querySelector(".account-chip")).toBeNull();
    expect(gis.initialize).not.toHaveBeenCalled();
    expect(nameInput().value).toMatch(/^[A-Z][a-z]+ [A-Z][a-z]+$/);   // a random name
    const labels = Array.from(host.querySelectorAll("button")).map((b) => b.textContent);
    expect(labels).not.toContain("Play bots");
    expect(labels).not.toContain("Create room");
    expect(labels).not.toContain("Find a game");
    // no accounts: guests still queue in either mode, with no way to sign in offered
    expect([...host.querySelectorAll(".play-mode button")].map((b) => b.textContent)).toEqual(["Ranked", "Casual"]);
    expect([...host.querySelectorAll(".play-ranked-row button")].map((b) => b.textContent)).toEqual(["Play", "Duo"]);
    expect(host.querySelector(".play-guest-line")?.textContent).toBe("Playing as a guest");
  });
  it("a guest's Play section has no heading, only the mode switch", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    await render();
    expect(host.querySelector(".play-label")).toBeNull();
    expect(host.querySelector(".play-mode")).not.toBeNull();
    expect(host.textContent).not.toMatch(/unranked/i);
  });
  it("while loading, nothing about accounts shows either", async () => {
    authState.current = { status: "loading", clientId: null, user: null };
    await render();
    expect(host.querySelector(".google-signin")).toBeNull();
    expect(host.querySelector(".account-chip")).toBeNull();
  });
});

describe("the lobby when the server cannot be reached", () => {
  it("keeps the Ranked section, with Play and Duo unavailable, instead of dropping it", async () => {
    authState.current = { status: "error", clientId: null, user: null };
    await render();
    expect([...host.querySelectorAll(".play-label")].map((h) => h.textContent)).toEqual(["Ranked"]);
    const ranked = host.querySelector("[data-testid=ranked-unavailable]")!;
    expect(ranked).not.toBeNull();
    const buttons = [...ranked.querySelectorAll<HTMLButtonElement>("button")];
    expect(buttons.map((b) => b.textContent)).toEqual(["Play", "Duo"]);
    expect(buttons.every((b) => b.disabled)).toBe(true);
    // a guest still gets a name to play under
    expect(nameInput().value).toMatch(/^[A-Z][a-z]+ [A-Z][a-z]+$/);
  });
});

describe("the lobby with sign-in ON", () => {
  const STATS = { name: "Jerry", rating: 1532, rank: 12, rounds: 80, provisional: false, levels_per_round: 0.4,
                  won_pct: 58, defender_won_pct: 61, attacker_won_pct: 54, best_streak: 7, games_won: 3,
                  week_delta: 8, history: [], recent_games: [], visible: true };
  beforeEach(() => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me/stats") return { status: 200, json: async () => STATS } as Response;
      return { status: 404, json: async () => ({}) } as Response;
    }) as typeof fetch;
  });
  afterEach(() => { window.history.replaceState(null, "", "/"); });

  it("signed out: the signed-in layout with a guest chip, the mode switch, Play and Duo", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    expect([...host.querySelectorAll(".play-mode button")].map((b) => b.textContent)).toEqual(["Ranked", "Casual"]);
    expect(host.textContent).not.toContain("Sign in to play ranked");
    expect(host.textContent).not.toContain("Your name");
    // the chip sits where an account's does: initial, name, the guest line for the rating, and a pencil
    const chip = host.querySelector<HTMLButtonElement>(".guest-pill")!;
    // first beside the art, which ends with the preview
    expect(chip.previousElementSibling).toBeNull();
    expect(chip.parentElement?.previousElementSibling?.lastElementChild?.className).toBe("lobby-preview");
    const name = chip.querySelector(".account-pill-name")!.textContent!;
    expect(name).toMatch(/^[A-Z][a-z]+ [A-Z][a-z]+$/);
    expect(chip.querySelector(".avatar")?.textContent).toBe(name.slice(0, 1));
    expect(chip.querySelector(".account-pill-rating")?.textContent).toBe("Guest");
    expect(chip.querySelector(".guest-pill-edit")).not.toBeNull();
    const row = [...host.querySelectorAll<HTMLButtonElement>(".play-ranked-row button")];
    expect(row.map((b) => b.textContent)).toEqual(["Play", "Duo"]);
    expect(row[0].className).toContain("gold");
    expect(host.querySelector(".play-guest-line")?.textContent).toBe("Playing as a guest · Sign in to be ranked");
    // no Create room or Play bots rows: Play opens every table
    expect(host.querySelector(".play-grp")).toBeNull();
    // the sign-in buttons appear only once asked for
    expect(host.querySelector(".google-signin")).toBeNull();
    act(() => host.querySelector<HTMLButtonElement>(".play-guest-signin")!.click());
    expect(host.querySelector(".google-signin")).not.toBeNull();
    expect(sent).toHaveLength(0);
    // Play queues a guest like anyone
    act(() => row[0].click());
    expect(sent).toEqual([{ type: "queue_join", mode: "ranked", name }]);
  });

  it("signed out: the chip opens the name editor, whose Done keeps the name", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    expect(host.querySelector(".q-sheet")).toBeNull();
    act(() => host.querySelector<HTMLButtonElement>(".guest-pill")!.click());
    type(nameInput(), "Ace");
    act(() => buttonNamed("Done").click());
    expect(host.querySelector(".q-layer:not(.q-out) .q-sheet")).toBeNull();
    expect(host.querySelector(".guest-pill .account-pill-name")?.textContent).toBe("Ace");
    expect(localStorage.getItem("shengji.name")).toBe("Ace");
  });

  it("signed in: an account chip under the preview opens the name editor, and there is no name field", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    const chip = host.querySelector<HTMLButtonElement>(".account-pill")!;
    // first beside the art, which ends with the preview
    expect(chip.previousElementSibling).toBeNull();
    expect(chip.parentElement?.previousElementSibling?.lastElementChild?.className).toBe("lobby-preview");
    expect(chip.querySelector("img.avatar")?.getAttribute("src")).toBe("https://img/j.png");
    expect(chip.querySelector(".account-pill-name")?.textContent).toBe("Jerry");
    expect(chip.querySelector(".account-pill-rating")?.textContent).toBe("1,532");
    expect(host.querySelector(".google-signin")).toBeNull();
    expect(nameInput()).toBeNull();
    expect(host.querySelector("button[aria-label='Random name']")).toBeNull();
    act(() => chip.click());
    expect(window.location.hash).toBe("#/me");
  });

  it("signed in: Ranked / Casual, then Play and Duo; no Create room or Play bots", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    expect([...host.querySelectorAll(".play-mode button")].map((b) => b.textContent)).toEqual(["Ranked", "Casual"]);
    const ranked = [...host.querySelectorAll(".play-ranked-row button")].map((b) => b.textContent);
    expect(ranked).toEqual(["Play", "Duo"]);
    expect(host.querySelector(".play-grp")).toBeNull();
    for (const gone of ["Create room", "Play bots"]) {
      expect([...host.querySelectorAll("button")].some((b) => b.textContent === gone)).toBe(false);
    }
    expect(host.textContent).not.toContain("Find a game");
    expect(host.querySelector(".game-subtitle")).toBeNull();
  });

  it("a blank avatar shows the initial", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: { ...JERRY, picture: null } };
    await render();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(host.querySelector(".account-pill .avatar")?.textContent).toBe("J");
  });

  it("stats that cannot load leave the rating out of the chip", async () => {
    globalThis.fetch = vi.fn(async () => ({ status: 500, json: async () => ({}) }) as Response) as typeof fetch;
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(host.querySelector(".account-pill-name")?.textContent).toBe("Jerry");
    expect(host.querySelector(".account-pill-rating")).toBeNull();
  });
});

const rerender = () => act(async () => root.render(<><Lobby status="open" /><IdentitySheet /></>));
const buttonNamed = (label: string) => Array.from(host.querySelectorAll("button")).find((b) => b.textContent === label)!;
/** A game in progress at `code`: Mei at seat 0, bots elsewhere. */
const inGame = (code: string) => ({
  type: "room_seats", room: code, in_game: true,
  seats: [0, 1, 2, 3].map((seat) => ({ seat, name: seat ? `Bot ${seat}` : "Mei", is_bot: seat > 0, connected: true,
                                       team: seat % 2, claimable: seat > 0, controller: seat ? "bot" : "human",
                                       reserved_secs: null })),
});
/** Join a room by its code: the peek, its panel, then the panel's Join
 *  under the player's name. */
const joinCode = (code = "ABCD") => {
  const box = host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!;
  type(box, code);
  act(() => buttonNamed("Join").click());
  act(() => { for (const fn of [...link.listeners]) fn(inGame(code)); });
  act(() => [...host.querySelectorAll<HTMLButtonElement>(".tp-join-code button")].find((b) => b.textContent === "Join")!.click());
};
/** The name the k-th join_room went with. */
const sentName = (k = 0) => (sent.filter((m) => (m as { type: string }).type === "table_join")[k] as { name: string }).name;
const isRandom = (v: string) => {
  const [adj, noun] = v.split(" ");
  return (NAME_ADJECTIVES as readonly string[]).includes(adj) && (NAME_NOUNS as readonly string[]).includes(noun);
};
async function remount() {
  act(() => root.unmount());
  host.remove();
  sent.length = 0;
  codes.reset();
  await render();
}

describe("signed in, the player plays under the account name", () => {
  const CAPTAIN = { ...JERRY, display_name: "Captain", name_shown: "Captain" };

  it("shows no name field; a code join sends the account name; Play queues at once", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: CAPTAIN };
    await render();
    expect(nameInput()).toBeNull();
    expect(saveRow()).toBeNull();
    expect(host.textContent).not.toContain("Your name");
    joinCode();
    answered();
    // Play joins the ranked queue with no sheet in between
    act(() => buttonNamed("Play").click());
    expect(document.querySelector(".q-sheet")).toBeNull();
    expect(sent.map((m) => (m as { type: string }).type)).toEqual(["table_peek", "table_join", "queue_join"]);
    expect(sentName(0)).toBe("Captain");
    expect(sent[2]).toEqual({ type: "queue_join", mode: "ranked" });
  });

  it("Duo opens your own table as a Duo: no sheet and no Duo code", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: CAPTAIN };
    await render();
    act(() => buttonNamed("Duo").click());
    expect(document.querySelector(".q-sheet")).toBeNull();
    expect(sent).toEqual([{ type: "queue_join", mode: "ranked", duo: true }]);
  });

  it("without a display name the first name is used, and a rename is followed at once", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    joinCode();
    expect(sentName()).toBe("Jerry");
    authState.current = { status: "in", clientId: "cid.apps", user: CAPTAIN };
    await rerender();
    answered();
    joinCode("WXYZ");
    expect(sentName(1)).toBe("Captain");
  });

  it("a guest name saved on this device is neither used nor overwritten", async () => {
    localStorage.setItem("shengji.name", "JY");
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    joinCode();
    expect(sentName()).toBe("Jerry");
    expect(localStorage.getItem("shengji.name")).toBe("JY");
  });

  it("while sign-in is loading nothing is filled; once signed in the field goes away", async () => {
    authState.current = { status: "loading", clientId: "cid.apps", user: null };
    await render();
    expect(nameInput().value).toBe("");
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await rerender();
    expect(nameInput()).toBeNull();
  });
});

describe("signed out, the guest names themselves", () => {
  const dice = () => { nameInput(); return host.querySelector<HTMLButtonElement>("button[aria-label='Random name']")!; };

  it("restores the name used last time, which a code join and Play save without asking", async () => {
    localStorage.setItem("shengji.name", "Ace");
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    expect(nameInput().value).toBe("Ace");
    expect(saveRow()).toBeNull();
    expect(host.querySelector(".account-edit")).toBeNull();
    type(nameInput(), "Deuce");
    joinCode();
    expect(sentName()).toBe("Deuce");
    expect(localStorage.getItem("shengji.name")).toBe("Deuce");
    await remount();
    expect(nameInput().value).toBe("Deuce");
    type(nameInput(), "Trey");
    act(() => buttonNamed("Play").click());
    expect(sent.at(-1)).toMatchObject({ type: "queue_join", name: "Trey" });
    expect(localStorage.getItem("shengji.name")).toBe("Trey");
  });

  it("with no saved name, a first visit gets a random name (sign-in off or signed out)", async () => {
    for (const status of ["off", "out"] as const) {
      localStorage.clear();
      authState.current = { status, clientId: status === "out" ? "cid.apps" : null, user: null };
      if (status === "off") await render(); else await remount();
      expect(isRandom(nameInput().value)).toBe(true);
      answered();
      joinCode();
      expect(sentName()).toBe(nameInput().value);
      expect(localStorage.getItem("shengji.name")).toBe(nameInput().value);
    }
  });

  it("the name field is a keyboard-friendly name entry that Enter puts away without submitting", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    await render();
    const input = nameInput();
    expect(input.getAttribute("enterkeyhint")).toBe("done");
    expect(input.getAttribute("spellcheck")).toBe("false");
    expect(input.getAttribute("autocapitalize")).toBe("words");
    expect(input.getAttribute("autocorrect")).toBe("off");
    act(() => input.focus());
    expect(document.activeElement).toBe(input);
    act(() => { input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
    expect(document.activeElement).not.toBe(input);
    expect(sent).toHaveLength(0);
  });

  it("the dice reroll the name, have an accessible label and never submit", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    await render();
    expect(dice().getAttribute("type")).toBe("button");
    for (let i = 0; i < 20; i++) {
      const before = nameInput().value;
      act(() => dice().click());
      expect(nameInput().value).not.toBe(before);
      expect(isRandom(nameInput().value)).toBe(true);
    }
    expect(sent).toHaveLength(0);
  });

  it("a name typed before sign-in resolves is kept, and a cleared field is not refilled", async () => {
    authState.current = { status: "loading", clientId: "cid.apps", user: null };
    await render();
    type(nameInput(), "Mine");
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await rerender();
    expect(nameInput().value).toBe("Mine");
    type(nameInput(), "");
    await rerender();
    expect(nameInput().value).toBe("");
  });

  it("with the name cleared, a code join stays enabled and picks a random name", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    await render();
    type(nameInput(), "");
    joinCode();
    expect(isRandom(sentName())).toBe(true);
    expect(nameInput().value).toBe(sentName());          // the field shows the name it went with
  });
});

describe("no connection", () => {
  // the iOS app plays on the device; a browser has no offline play
  beforeEach(() => {
    (window as unknown as { Capacitor: unknown }).Capacitor = {
      isNativePlatform: () => true,
      registerPlugin: () => new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
    };
  });
  afterEach(() => {
    vi.useRealTimers();
    delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  });

  async function renderAt(status: "open" | "closed" | "connecting") {
    if (!host || !host.isConnected) {
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
    }
    await act(async () => root.render(<><Lobby status={status} /><IdentitySheet /></>));
  }

  it("shows no connection row of its own, and after 4 s shows the Play tab's offline state", async () => {
    vi.useFakeTimers();
    authState.current = { status: "off", clientId: null, user: null };
    await renderAt("connecting");
    // App's one pill speaks for the socket
    const rows = () => host.querySelector(".play-conn, .reconnect-banner, .conn-lost");
    expect(rows()).toBeNull();
    // the presence line is Play's connection status
    expect(host.querySelector(".play-presence")?.textContent).toBe("Connecting…");
    expect(buttonNamed("Play").disabled).toBe(true);    // not yet known to be offline
    await act(async () => { vi.advanceTimersByTime(STALL_MS - 1); });
    expect(host.querySelector(".play-offline")).toBeNull();
    await act(async () => { vi.advanceTimersByTime(1); });
    expect(host.querySelector(".play-offline")).not.toBeNull();
    expect(host.querySelector(".play-presence.offline")?.textContent).toBe("Offline");
    expect(rows()).toBeNull();
    expect(reconnects.n).toBe(0);
    // a connection brings the online Play tab back at once, and says nothing while all is well
    await renderAt("open");
    expect(host.querySelector(".play-offline")).toBeNull();
    expect(host.textContent).not.toContain("Connected");
  });

  it("with no connection Casual is the only mode, and Play opens the offline table; the rest is disabled", async () => {
    vi.useFakeTimers();
    const start = vi.spyOn(offlineGame, "startFromPlay").mockImplementation(() => {});
    try {
      authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
      await renderAt("closed");
      await act(async () => { vi.advanceTimersByTime(STALL_MS); });
      expect(buttonNamed("Ranked").disabled).toBe(true);
      expect(buttonNamed("Casual").getAttribute("aria-pressed")).toBe("true");
      for (const label of ["Duo", "Join"]) expect(buttonNamed(label).disabled).toBe(true);
      expect(host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!.disabled).toBe(true);
      expect(host.textContent).not.toContain("Play bots");
      expect(host.textContent).not.toContain("Create room");
      const play = buttonNamed("Play");
      expect(play.className).toContain("gold");
      expect(play.disabled).toBe(false);
      act(() => play.click());
      expect(start).toHaveBeenCalledTimes(1);
      expect(sent).toHaveLength(0);
    } finally {
      start.mockRestore();
    }
  });

  it("after the stall the app's code box still takes a nearby table's code: nearby play needs no server", async () => {
    vi.useFakeTimers();
    await setNearbyGateForTests({ beta: true });
    const open = vi.spyOn(nearbyJoin, "open").mockImplementation(() => {});
    try {
      authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
      await renderAt("closed");
      await act(async () => { vi.advanceTimersByTime(STALL_MS); });
      expect(host.querySelector(".play-offline")).not.toBeNull();
      const box = host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!;
      expect(box.disabled).toBe(false);
      // a 4-character room code still waits for the server
      type(box, "AB12");
      expect(buttonNamed("Join").disabled).toBe(true);
      type(host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!, "K7Q2M");
      const join = buttonNamed("Join");
      expect(join.disabled).toBe(false);
      act(() => join.click());
      expect(open).toHaveBeenCalledTimes(1);
      expect(open.mock.calls[0][0]).toBe("K7Q2M");
      expect(sent).toHaveLength(0);
    } finally {
      open.mockRestore();
      resetNearbyGateForTests();
    }
  });

  it("connected, Play offline beside How to play opens the offline table; the server is not asked", async () => {
    const start = vi.spyOn(offlineGame, "startFromPlay").mockImplementation(() => {});
    try {
      authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
      await renderAt("open");
      const entry = host.querySelector(".howto-entry")!;
      const link = [...entry.querySelectorAll("button")].find((b) => b.textContent === "Play offline")!;
      expect(link.className).toContain("howto-link");
      act(() => link.click());
      expect(start).toHaveBeenCalledTimes(1);
      expect(sent).toHaveLength(0);
    } finally {
      start.mockRestore();
    }
  });

  it("in a browser, after 4 s Play keeps its own controls, disabled, and nothing offers the bots", async () => {
    delete (window as unknown as { Capacitor?: unknown }).Capacitor;
    vi.useFakeTimers();
    const start = vi.spyOn(offlineGame, "startFromPlay").mockImplementation(() => {});
    try {
      authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
      await renderAt("closed");
      await act(async () => { vi.advanceTimersByTime(STALL_MS); });
      expect(host.querySelector(".play-offline")).toBeNull();
      expect(host.querySelector(".play-presence")?.textContent).toBe("Connecting…");
      expect(buttonNamed("Play").disabled).toBe(true);
      act(() => buttonNamed("Play").click());
      expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Guides");
      expect(start).not.toHaveBeenCalled();
      await renderAt("open");
      expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Guides");
    } finally {
      start.mockRestore();
    }
  });

  it("connected, Play queues online (never the offline game)", async () => {
    const start = vi.spyOn(offlineGame, "startFromPlay").mockImplementation(() => {});
    try {
      authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
      await renderAt("open");
      act(() => buttonNamed("Play").click());
      expect(start).not.toHaveBeenCalled();
      expect(sent).toMatchObject([{ type: "queue_join" }]);
    } finally {
      start.mockRestore();
    }
  });
});

describe("the lobby preview and the How to play entry", () => {
  const preview = () => host.querySelector(".lobby-preview");

  it("draws a live trick with the table's cards, not a video", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    await render();
    expect(host.querySelector("video")).toBeNull();
    expect(preview()!.getAttribute("aria-hidden")).toBe("true");
    expect(preview()!.querySelectorAll(".card").length).toBeGreaterThan(0);
  });

  it("shows the preview signed in, signed out, while loading and with sign-in off", async () => {
    for (const state of [
      { status: "in", clientId: "cid", user: JERRY },
      { status: "out", clientId: "cid", user: null },
      { status: "loading", clientId: null, user: null },
      { status: "off", clientId: null, user: null },
    ] as AuthState[]) {
      authState.current = state;
      await render();
      expect(preview()).not.toBeNull();
      act(() => root.unmount());
      host.remove();
    }
    await render(); // afterEach unmounts once more
  });

  it("reduced motion shows one still frame", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    const mm = window.matchMedia;
    window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q })) as unknown as typeof window.matchMedia;
    try {
      await render();
    } finally {
      window.matchMedia = mm;
    }
    expect(host.querySelector("video")).toBeNull();
    expect(preview()!.getAttribute("data-still")).toBe("true");
  });

  it("How to play opens #/howto", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    await render();
    const entry = host.querySelector(".howto-entry")!;
    expect(entry.querySelector("button")!.textContent).toBe("How to play");
    try {
      act(() => entry.querySelector<HTMLButtonElement>("button")!.click());
      expect(window.location.hash).toBe("#/howto");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("help and policy links", () => {
  it("Play keeps the How to play line and leaves Privacy and Support to the Me tab", async () => {
    for (const current of [{ status: "out", clientId: "cid", user: null },
                           { status: "in", clientId: "cid", user: JERRY }] as AuthState[]) {
      authState.current = current;
      if (host) { act(() => root.unmount()); host.remove(); }
      await render();
      expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Guides");
      expect(host.querySelector(".info-links")).toBeNull();
      expect(host.querySelector("a[href='/privacy'], a[href='/support']")).toBeNull();
    }
  });

  it("the website's line links the guides in the reader's language, and not the ladder before its announcement", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    await render();
    const links = [...host.querySelectorAll<HTMLAnchorElement>(".howto-entry a")];
    expect(links.map((a) => [a.className, a.getAttribute("href"), a.textContent])).toEqual([["howto-link", "/guides", "Guides"]]);
    expect(links[0].hasAttribute("target")).toBe(false);
    expect(host.querySelector(".howto-entry a[href='/ladder']")).toBeNull();
  });

  it("in Chinese the Guides link opens that script's hub", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    for (const [lang, href, label] of [["zh-Hans", "/zh/guides", "指南"], ["zh-Hant", "/zh-hant/guides", "指南"]] as const) {
      setLanguageChoice(lang);
      try {
        if (host) { act(() => root.unmount()); host.remove(); }
        await render();
        const a = host.querySelector<HTMLAnchorElement>(".howto-entry a")!;
        expect([a.getAttribute("href"), a.textContent]).toEqual([href, label]);
      } finally {
        setLanguageChoice("system");
      }
    }
  });

  it("a tap on Guides is counted as one enum tap before the page leaves", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    await render();
    telemetry.reset();
    sent.length = 0;
    const stay = (e: Event) => e.preventDefault();
    host.addEventListener("click", stay);
    try {
      act(() => host.querySelector<HTMLAnchorElement>(".howto-entry a")!.click());
    } finally {
      host.removeEventListener("click", stay);
    }
    const batches = sent.filter((m) => (m as { type?: string }).type === "client_event") as { events: Record<string, unknown>[] }[];
    const taps = batches.flatMap((b) => b.events).filter((e) => e.e === "tap");
    expect(taps.map((e) => e.id)).toEqual(["guides_open"]);
  });

  it("the app keeps How to play alone: no link leaves it for the website", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true,
      registerPlugin: () => new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
    };
    try {
      await render();
      expect(host.querySelector(".howto-entry a")).toBeNull();
      expect(host.querySelector(".howto-entry")?.textContent).not.toContain("Guides");
    } finally {
      delete (window as unknown as { Capacitor?: unknown }).Capacitor;
    }
  });
});

describe("the App Store badge", () => {
  const badge = () => host.querySelector<HTMLAnchorElement>("a.app-store-badge");

  it("the website shows Apple's badge under the controls, linked to the app's page", async () => {
    for (const current of [{ status: "out", clientId: "cid", user: null },
                           { status: "in", clientId: "cid", user: JERRY },
                           { status: "off", clientId: null, user: null }] as AuthState[]) {
      authState.current = current;
      if (host) { act(() => root.unmount()); host.remove(); }
      await render();
      const a = badge();
      expect(a).not.toBeNull();
      expect(a!.getAttribute("href")).toBe("https://apps.apple.com/app/id6833598710?pt=129785150&ct=play-tab-web");
      // the site opens its links in the same tab
      expect(a!.hasAttribute("target")).toBe(false);
      const img = a!.querySelector("img")!;
      expect(img.getAttribute("src")).toBe("/badges/app-store-en.svg");
      expect(img.getAttribute("alt")).toBe("Download on the App Store");
      // the alt text is its only copy, and it sits after How to play
      expect(a!.textContent).toBe("");
      expect(host.querySelector(".howto-entry")!.compareDocumentPosition(a!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it("the app does not show it", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true,
      registerPlugin: () => new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
    };
    try {
      await render();
      expect(host.querySelector(".howto-entry")).not.toBeNull();
      expect(badge()).toBeNull();
    } finally {
      delete (window as unknown as { Capacitor?: unknown }).Capacitor;
    }
  });

  it("a tap is counted as one enum tap and nothing else", async () => {
    authState.current = { status: "out", clientId: "cid", user: null };
    await render();
    telemetry.reset();       // earlier tests' events stay out of this batch
    sent.length = 0;
    const stay = (e: Event) => e.preventDefault();
    host.addEventListener("click", stay);
    try {
      act(() => badge()!.click());
    } finally {
      host.removeEventListener("click", stay);
    }
    const batches = sent.filter((m) => (m as { type?: string }).type === "client_event") as { events: Record<string, unknown>[] }[];
    const taps = batches.flatMap((b) => b.events).filter((e) => e.e === "tap");
    expect(taps.map((e) => e.id)).toEqual(["app_store_badge"]);
    expect(Object.keys(taps[0]).sort()).toEqual(["e", "id", "t"]);
  });
});

describe("starting a game waits for the server", () => {
  const button = (text: RegExp) => [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => text.test(b.textContent ?? ""))!;
  const serverSays = (m: unknown) => act(() => { for (const fn of [...link.listeners]) fn(m); });

  beforeEach(() => { authState.current = { status: "off", clientId: null, user: null }; });
  it("there is no way to create a room", async () => {
    await render();
    expect(button(/Create/)).toBeUndefined();
  });

  it("Join says Joining… while the code is peeked, and a game in progress opens its panel", async () => {
    await render();
    const code = host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!;
    type(code, "abcd");
    act(() => button(/^Join$/).click());
    expect(sent).toEqual([{ type: "table_peek", code: "ABCD" }]);
    expect(button(/Joining…/).getAttribute("aria-busy")).toBe("true");
    act(() => button(/Joining…/).click());
    expect(sent).toHaveLength(1);
    // a game in progress never seats you unseen: its panel shows who is there
    serverSays(inGame("ABCD"));
    expect(sent).toHaveLength(1);
    const panel = host.querySelector(".tp-join-code")!;
    expect(panel.querySelector(".tp-title")?.textContent).toBe("Join Mei");
    // you glow in the first bot seat; another bot seat moves you there
    expect(panel.querySelector(".tp-seat.you.picked")?.getAttribute("aria-label")).toBe("You, your team");
    const other = [...panel.querySelectorAll<HTMLButtonElement>("button.tp-seat")];
    expect(other.map((b) => b.getAttribute("aria-label"))).toEqual(expect.arrayContaining(["Bot, your team. Sit here"]));
    act(() => other.find((b) => b.getAttribute("aria-label") === "Bot, your team. Sit here")!.click());
    act(() => button(/^Join$/).click());
    expect(sent.at(-1)).toMatchObject({ type: "table_join", code: "ABCD", seat: 3, expect: "room" });
    expect(button(/Joining…/).disabled).toBe(true);
    serverSays({ type: "error", code: "same_device", message: "Someone on this device is already at that table." });
    expect(button(/^Join$/).disabled).toBe(false);
  });

  it("a code that names nothing frees Join and says so in the one toast, once", async () => {
    await render();
    const code = host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!;
    type(code, "ZZZZ");
    act(() => button(/^Join$/).click());
    serverSays({ type: "error", code: "room_not_found", peek: "ZZZZ", message: "No table has that code." });
    expect(button(/^Join$/).disabled).toBe(false);
    expect(currentToast()?.text).toBe("No table has that code.");
    expect(currentToast()?.info).toBeUndefined();
    // no line of the lobby's own, and no panel
    expect(host.querySelector(".join-error, .lobby-error, .tp-join-code")).toBeNull();
    expect(sent).toEqual([{ type: "table_peek", code: "ZZZZ" }]);
  });

  it("a full table shows its panel with Join disabled", async () => {
    await render();
    type(host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!, "ABCD");
    act(() => button(/^Join$/).click());
    const full = inGame("ABCD");
    full.seats = full.seats.map((sd) => ({ ...sd, name: sd.seat ? `P${sd.seat}` : "Mei", is_bot: false,
                                            claimable: false, controller: "human" }));
    serverSays(full);
    expect(host.querySelector(".tp-join-code .tp-line")?.textContent).toBe("Table is full");
    expect(host.querySelector(".tp-join-code .tp-seat.picked")).toBeNull();
    expect(button(/^Join$/).disabled).toBe(true);
  });
});

describe("a guest's random name", () => {
  it("is saved when it is first made, so the next page load shows the same one", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    const first = nameInput().value;
    expect(isRandom(first)).toBe(true);
    expect(localStorage.getItem("shengji.name")).toBe(first);
    guestName.reset();
    await remount();
    expect(nameInput().value).toBe(first);
  });
});

describe("an invite link opens the Join panel", () => {
  const serverSays = (m: unknown) => act(() => { for (const fn of [...link.listeners]) fn(m); });
  const types = () => sent.map((m) => (m as { type: string }).type);
  const panel = () => host.querySelector<HTMLElement>(".tp-join-code");
  const panelButton = (label: string) =>
    [...panel()!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label)!;
  /** The link is taken on the first open socket, and its panel peeks its seats. */
  const linkOpens = () => {
    act(() => { for (const fn of [...link.status]) fn("open"); });
  };
  const SEATS = { type: "room_seats", room: "ABCD", in_game: false,
                  seats: [{ seat: 0, name: "Jerry", is_bot: false, connected: true, team: 0, claimable: false }] };
  beforeEach(() => { window.history.replaceState(null, "", "/?code=abcd"); });
  afterEach(() => { window.history.replaceState(null, "", "/"); });

  it("a first-time guest is not asked for a name: Join goes in under the chip's random name", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    expect(host.querySelector(".q-layer:not(.q-out) .q-sheet")).toBeNull();
    expect(types()).toEqual(["table_peek"]);
    serverSays(SEATS);
    expect(panel()?.querySelector(".tp-title")?.textContent).toBe("Join Jerry");
    expect(types()).not.toContain("table_join");
    const random = host.querySelector(".guest-pill")?.textContent ?? "";
    const chosen = localStorage.getItem("shengji.name")!;
    expect(isRandom(chosen)).toBe(true);
    expect(random).toContain(chosen);
    act(() => panelButton("Join").click());
    expect(sent.at(-1)).toMatchObject({ type: "table_join", code: "ABCD", expect: "room", name: chosen });
    expect(window.location.search).toBe("");
  });

  it("the random name is edited from the chip, and Join uses the edit", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    serverSays(SEATS);
    type(nameInput(), "Robin");
    act(() => buttonNamed("Done").click());
    act(() => panelButton("Join").click());
    expect(sent.at(-1)).toMatchObject({ type: "table_join", code: "ABCD", expect: "room", name: "Robin" });
  });

  it("a guest with a saved name joins under it", async () => {
    localStorage.setItem("shengji.name", "Ace");
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    serverSays(SEATS);
    act(() => panelButton("Join").click());
    expect(sent.at(-1)).toMatchObject({ type: "table_join", code: "ABCD", expect: "room", name: "Ace" });
  });

  it("a signed-in player joins under the account name", async () => {
    authState.current = { status: "in", clientId: "cid.apps", user: JERRY };
    await render();
    linkOpens();
    serverSays(SEATS);
    act(() => panelButton("Join").click());
    expect(sent.at(-1)).toMatchObject({ type: "table_join", code: "ABCD", expect: "room", name: "Jerry" });
  });

  it("a Play table's code opens the panel too, and Join sits there through the queue", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    expect(panel()?.querySelector(".tp-title")?.textContent).toBe("Join ABCD");
    expect(types()).toEqual(["table_peek"]);
    serverSays({ type: "room_seats", room: "ABCD", table: true, mode: "ranked", in_game: false,
                 allow_joiners: true, full: false, closed: false,
                 seats: [0, 1, 2, 3].map((seat) => ({ seat, team: seat % 2, state: seat ? "open" : "taken",
                                                      name: seat ? null : "Jerry", ready: false })) });
    expect(panel()?.querySelector(".tp-title")?.textContent).toBe("Join Jerry");
    // you glow where the table's rule seats you: across from its host
    expect(panel()?.querySelectorAll(".tp-seat.open")).toHaveLength(2);
    expect(panel()?.querySelectorAll(".tp-seat.you.picked")).toHaveLength(1);
    expect(panel()?.querySelector("button.tp-seat")).toBeNull();
    act(() => panelButton("Join").click());
    expect(sent.at(-1)).toEqual({ type: "table_join", code: "ABCD", name: localStorage.getItem("shengji.name") });
  });

  it("Not now drops the link and puts Play back", async () => {
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    serverSays(SEATS);
    act(() => panelButton("Not now").click());
    expect(panel()).toBeNull();
    expect(window.location.search).toBe("");
    expect(types()).not.toContain("table_join");
  });

  it("a room that is gone leaves the guest on Play, saying so", async () => {
    localStorage.setItem("shengji.name", "Ace");
    authState.current = { status: "out", clientId: "cid.apps", user: null };
    await render();
    linkOpens();
    serverSays({ type: "error", code: "room_not_found", peek: "ABCD", message: "No table has that code." });
    expect(currentToast()?.text).toBe("No table has that code.");
    expect(host.querySelector(".lobby-error")).toBeNull();
    expect(panel()).toBeNull();
    expect(window.location.search).toBe("");
    expect(types()).toEqual(["table_peek"]);
  });
});


describe("Play tab telemetry", () => {
  const button = (text: RegExp) => [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => text.test(b.textContent ?? ""))!;
  const taps = () => telemetry.pending().filter((e) => e.e === "tap").map((e) => (e as { id: string }).id);
  const screens = () => telemetry.pending().filter((e) => e.e === "screen").map((e) => (e as { name: string }).name);

  it("Play is a screen, and Play, Duo, a code's Join and How to play are taps", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    telemetry.reset();
    await render();
    expect(screens()).toEqual(["play"]);
    act(() => button(/^Play$/).click());
    answered();
    act(() => button(/^Duo$/).click());
    answered();
    type(host.querySelector<HTMLInputElement>("input[aria-label='Table code']")!, "abcd");
    act(() => button(/^Join$/).click());
    try {
      act(() => host.querySelector<HTMLButtonElement>(".howto-entry button")!.click());
    } finally {
      window.history.replaceState(null, "", "/");
    }
    expect(taps()).toEqual(["play", "duo", "join_code", "howto_open"]);
    for (const e of telemetry.pending()) {
      expect(Object.values(e).every((v) => typeof v !== "string" || /^[a-z_0-9-]+$/.test(v))).toBe(true);
    }
    telemetry.reset();
  });

  it("the guest's name sheet is a screen, and the one before it again when it shuts", async () => {
    authState.current = { status: "off", clientId: null, user: null };
    telemetry.reset();
    await render();
    nameInput();
    expect(screens()).toEqual(["play", "name_sheet"]);
    act(() => guestName.close());
    expect(screens()).toEqual(["play", "name_sheet", "play"]);
    telemetry.reset();
  });
});
