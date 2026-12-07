import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Leaderboard, { Row } from "./Leaderboard";
import { IdentitySheet } from "./GuestChip";
import { guestName } from "../guestName";
import { auth } from "../auth";
import { forgetHomeSession } from "../home/session";
import type { Leaderboard as Board, LeaderRow } from "../ratings/api";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

/** A row as the server sends it: This week's rows still carry
 *  `week_rank_move`, which the board does not draw. */
function row(over: Partial<LeaderRow> & { week_rank_move?: number | null }): LeaderRow {
  return { rank: 1, name: "Ann", rating: 1700, rounds: 120, levels_per_round: 0.31,
           provisional: false, you: false, ...over };
}

const week: Board = {
  period: "week",
  players: [
    row({ rank: 1, name: "Shrewd", rating: 1712, week_rank_move: 2, streak: 5 }),
    row({ rank: 2, name: "sk", rating: 1694, week_rank_move: 0, streak: 1 }),
    row({ rank: 3, name: "Bold", rating: 1540, rounds: 14, provisional: true, week_rank_move: null, streak: 2 }),
    row({ rank: 4, name: "Quiet", rating: 1480, levels_per_round: -0.04, week_rank_move: -3 }),
  ],
  me: row({ rank: 26, name: "Jerry", rating: 1210, rounds: 58, levels_per_round: -0.2, week_rank_move: -1, you: true }),
  anchor: { name: "Sheng Ji bot", rating: 1500 },
};
const guestWeek: Board = { ...week, me: null };

let signedIn = true;
const calls: string[] = [];
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  forgetHomeSession();
  guestName.reset();
  calls.length = 0;
  signedIn = true;
  auth.reset();
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);
    if (url === "/api/auth/config") return { status: 200, json: async () => ({ google_client_id: "cid" }) } as Response;
    if (url === "/api/me") return { status: 401, json: async () => ({}) } as Response;
    // like the server, `me` is the account the session cookie belongs to
    const who = auth.state.status === "in" && auth.state.user ? auth.state.user.name_shown : "Jerry";
    const body = url.endsWith("period=week") ? (signedIn ? { ...week, me: { ...week.me!, name: who } } : guestWeek)
      : { ...week, period: "all", players: [row({ rank: 1, name: "Jerry", you: true })], me: row({ rank: 1, name: "Jerry", you: true }) };
    return { status: 200, json: async () => body } as Response;
  }) as typeof fetch;
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  auth.reset();
});

async function render() {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => { root.render(<><Leaderboard /><IdentitySheet /></>); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}

const lbCalls = () => calls.filter((c) => c.startsWith("/api/leaderboard"));

it("defaults to This week", async () => {
  await render();
  expect(lbCalls()).toEqual(["/api/leaderboard?period=week"]);
  const seg = [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")];
  expect(seg.map((b) => b.textContent)).toEqual(["This week", "All time"]);
  expect(seg[0].getAttribute("aria-pressed")).toBe("true");
  expect(host.querySelector(".large-title")?.textContent).toBe("Leaderboard");
});

it("lists the players without a bot row and pins the viewer's own row", async () => {
  await render();
  const listed = [...host.querySelectorAll(".lb-list")[0].querySelectorAll(".lb-row")];
  expect(listed.map((r) => r.querySelector(".lb-name-text")?.textContent ?? r.textContent))
    .toEqual(["Shrewd", "sk", "Bold", "Quiet"]);
  expect(host.querySelector(".lb-row.anchor")).toBeNull();
  expect(host.textContent).not.toContain("Sheng Ji bot");
  expect(listed[0].querySelector(".lb-rank.top")?.textContent).toBe("1");
  const pinned = host.querySelector(".lb-pin .lb-row.me")!;
  expect(pinned.querySelector(".lb-rank")!.textContent).toBe("26");
  expect(pinned.querySelector(".lb-name")!.textContent).toBe("Jerry (you)");
  // "(you)" is its own box beside the name, so a long name truncates before it
  expect(pinned.querySelector(".lb-name-text")!.textContent).toBe("Jerry");
  expect(pinned.querySelector(".lb-name-text + .lb-you")!.textContent).toBe(" (you)");
  expect(host.querySelector(".lb-delta")).toBeNull();
});

it("ratings carry a thousands separator", async () => {
  await render();
  const listed = [...host.querySelectorAll(".lb-list")[0].querySelectorAll(".lb-row:not(.anchor)")];
  expect(listed.map((r) => r.querySelector(".lb-rating")?.textContent)).toEqual(["1,712", "1,694", "1,540", "1,480"]);
  expect(host.querySelector(".lb-pin .lb-rating")?.textContent).toBe("1,210");
});

it("with the server unreachable a guest still sees the Sign in row, whose sheet shows sign-in unavailable", async () => {
  globalThis.fetch = vi.fn(async () => { throw new TypeError("Failed to fetch"); }) as typeof fetch;
  await auth.init();
  expect(auth.state.status).toBe("error");
  await render();
  const row = host.querySelector<HTMLButtonElement>(".lb-rated .lb-signin")!;
  expect(row.textContent).toBe("Sign in to be ranked");
  act(() => row.click());
  const sheet = document.querySelector(".identity-sheet")!;
  const btn = sheet.querySelector<HTMLButtonElement>("[data-testid=signin-unavailable] button")!;
  expect(btn.disabled).toBe(true);
  expect(sheet.querySelector(".signin-upsell")?.textContent).toBe("Can't reach the server");
});

it("with only sign-in out of reach, the board shows and the Sign in row stays", async () => {
  const real = globalThis.fetch;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === "/api/auth/config") return { status: 503, json: async () => ({}) } as Response;
    return real(input);
  }) as typeof fetch;
  signedIn = false;
  await auth.init();
  expect(auth.state.status).toBe("error");
  await render();
  expect(host.querySelectorAll(".lb-list .lb-row:not(.anchor)").length).toBeGreaterThan(0);
  expect(host.querySelector(".lb-page .lb-rated .lb-signin")).not.toBeNull();
});

it("marks provisional players with a new chip", async () => {
  await render();
  const chips = [...host.querySelectorAll(".lb-new")];
  expect(chips).toHaveLength(1);
  expect(chips[0].closest(".lb-row")!.textContent).toContain("Bold");
});

it("shows a day streak of 2 or more as a flame and the number, after the name's tags", async () => {
  await render();
  const streaks = [...host.querySelectorAll(".lb-row .streak-chip")];
  // one day (sk) and no number (Quiet, an older server) show nothing
  expect(streaks.map((s) => [s.closest(".lb-row")!.querySelector(".lb-name-text")!.textContent, s.textContent]))
    .toEqual([["Shrewd", "5"], ["Bold", "2"]]);
  // the flame is the app's line icon, not an emoji
  expect(streaks.every((s) => s.querySelector("svg.line-icon"))).toBe(true);
  // the flame follows the new chip and the you label, so a long name truncates first
  expect([...streaks[1].parentElement!.children].map((c) => c.className))
    .toEqual(["lb-name-text", "lb-new", "streak-chip"]);
  const own = document.createElement("ul");
  host.appendChild(own);
  const ownRoot = createRoot(own);
  act(() => ownRoot.render(<Row row={row({ name: "Jerry", you: true, provisional: true, streak: 12 })} />));
  expect([...own.querySelector(".lb-name")!.children].map((c) => [c.className, c.textContent]))
    .toEqual([["lb-name-text", "Jerry"], ["lb-you", " (you)"], ["lb-new", "new"], ["streak-chip", "12"]]);
  act(() => ownRoot.unmount());
});

it("switches to all time and does not pin a row already in the list", async () => {
  await render();
  const all = [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")].find((b) => b.textContent === "All time")!;
  expect(all.getAttribute("aria-pressed")).toBe("false");
  await act(async () => { all.click(); await new Promise((r) => setTimeout(r, 0)); });
  expect(lbCalls()).toEqual(["/api/leaderboard?period=week", "/api/leaderboard?period=all"]);
  expect(all.getAttribute("aria-pressed")).toBe("true");
  expect(host.querySelectorAll(".lb-row.me")).toHaveLength(1);
  expect(host.querySelector(".lb-pin")).toBeNull();
});

it("a guest reads the board, with one Sign in row where their own row would be, which opens the one sheet", async () => {
  signedIn = false;
  await act(async () => { await auth.init(); });
  expect(auth.state.status).toBe("out");
  await render();
  expect(host.querySelectorAll(".lb-list .lb-row:not(.anchor)")).toHaveLength(4);
  expect(host.querySelector(".lb-row.me")).toBeNull();
  const card = host.querySelector(".lb-page .lb-rated")!;
  expect(card.querySelectorAll("button")).toHaveLength(1);
  expect(card.textContent).toBe("Sign in to be ranked");
  expect(card.querySelector(".google-signin")).toBeNull();
  // it follows the board in the page, not pinned to the screen's bottom
  expect(host.querySelector(".lb-pin")).toBeNull();
  expect(card.previousElementSibling?.classList.contains("lb-list")).toBe(true);
  expect(document.querySelector(".identity-sheet")).toBeNull();
  act(() => card.querySelector<HTMLButtonElement>(".lb-signin")!.click());
  const sheet = document.querySelector(".identity-sheet")!;
  expect(sheet.querySelector("input[aria-label='Your name']")).not.toBeNull();
  expect(sheet.querySelector(".google-signin")).not.toBeNull();
});

it("review: account change must not reuse another viewer's personalized board", async () => {
  auth.signedIn({name:"Jerry",email:"j@x",picture:null,display_name:null,name_shown:"Jerry"});
  await render();
  expect(host.textContent).toContain("Jerry (you)");
  await act(async () => { auth.signedIn({name:"Alice",email:"a@x",picture:null,display_name:null,name_shown:"Alice"}); });
  expect(host.textContent).not.toContain("Jerry (you)");
});

describe("viewer changes", () => {
  const user = (name: string) => ({ name, email: `${name.toLowerCase()}@x`, picture: null, display_name: null,
                                    name_shown: name });
  // the board as the server personalises it: the cookie's account owns `me`
  let viewer: string | null = null;
  const boardFor = (who: string | null): Board =>
    who === null ? guestWeek : { ...week, me: row({ rank: 26, name: who, rating: 1210, you: true }) };
  type Pending = { resolve: (r: Response) => void };
  let pending: Pending[] = [];
  let mode: "serve" | "hold" | "fail" = "serve";
  const ok = (body: unknown) => ({ status: 200, json: async () => body }) as Response;
  beforeEach(() => {
    viewer = null;
    pending = [];
    mode = "serve";
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      calls.push(url);
      if (url === "/api/auth/config") return ok({ google_client_id: "cid" });
      if (url === "/api/me") return { status: 401, json: async () => ({}) } as Response;
      if (url === "/api/auth/logout") return ok({});
      const body = boardFor(viewer);
      if (mode === "fail") return { status: 503, json: async () => ({}) } as Response;
      if (mode === "hold") return new Promise<Response>((resolve) => pending.push({ resolve }));
      return ok(body);
    }) as typeof fetch;
  });
  const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  const pinnedName = () => host.querySelector(".lb-pin .lb-name")?.textContent ?? null;
  const signIn = async (name: string) => {
    viewer = name;
    await act(async () => { auth.signedIn(user(name)); });
    await settle();
  };
  const signOut = async () => {
    viewer = null;
    await act(async () => { await auth.signOut(); });
    await settle();
  };

  it("guest to account: the board reloads with the new account's own row", async () => {
    await act(async () => { await auth.init(); });
    await render();
    expect(host.querySelector(".lb-page .lb-signin")).not.toBeNull();
    expect(lbCalls()).toHaveLength(1);
    await signIn("Jerry");
    expect(lbCalls()).toHaveLength(2);
    expect(pinnedName()).toBe("Jerry (you)");
    expect(host.querySelector(".lb-signin")).toBeNull();
  });

  it("account A, guest, account B: each sees only their own row", async () => {
    await act(async () => { await auth.init(); });
    await signIn("Jerry");
    await render();
    expect(pinnedName()).toBe("Jerry (you)");
    await signOut();
    expect(host.textContent).not.toContain("(you)");
    expect(host.querySelector(".lb-page .lb-signin")).not.toBeNull();
    await signIn("Alice");
    expect(pinnedName()).toBe("Alice (you)");
    expect(host.textContent).not.toContain("Jerry (you)");
  });

  it("a slow refresh after a viewer change shows loading, not the previous viewer's board", async () => {
    await signIn("Jerry");
    await render();
    expect(pinnedName()).toBe("Jerry (you)");
    mode = "hold";
    await signIn("Alice");
    expect(host.textContent).not.toContain("Jerry (you)");
    expect(host.querySelector(".skel-wrap[role=status]")?.textContent).toBe("Loading…");
    await act(async () => { pending.forEach((p) => p.resolve(ok(boardFor("Alice")))); });
    await settle();
    expect(pinnedName()).toBe("Alice (you)");
  });

  it("a failed refresh after a viewer change shows the failure, not the previous viewer's board", async () => {
    await signIn("Jerry");
    await render();
    expect(pinnedName()).toBe("Jerry (you)");
    mode = "fail";
    await signIn("Alice");
    expect(host.textContent).not.toContain("Jerry (you)");
    expect(host.querySelector(".lobby-error")?.textContent).toBe("Could not load the leaderboard.");
    // remounting while the server still fails does not bring Jerry's board back
    act(() => root.unmount());
    host.remove();
    await render();
    expect(host.textContent).not.toContain("Jerry (you)");
    expect(host.querySelector(".lobby-error")).not.toBeNull();
  });

  it("a late response for the previous viewer is ignored", async () => {
    await signIn("Jerry");
    mode = "hold";
    await render();
    expect(pending).toHaveLength(1);
    const jerrys = pending[0];
    await signIn("Alice");
    expect(pending).toHaveLength(2);
    await act(async () => { pending[1].resolve(ok(boardFor("Alice"))); });
    await settle();
    expect(pinnedName()).toBe("Alice (you)");
    await act(async () => { jerrys.resolve(ok(boardFor("Jerry"))); });
    await settle();
    expect(pinnedName()).toBe("Alice (you)");
    // nor was it cached for Alice: a remount draws Alice's board at once
    act(() => root.unmount());
    host.remove();
    await render();
    expect(pinnedName()).toBe("Alice (you)");
    expect(host.textContent).not.toContain("Jerry (you)");
  });

  it("signing out and back in as the same account does not draw the old session's board", async () => {
    await signIn("Jerry");
    await render();
    expect(pinnedName()).toBe("Jerry (you)");
    act(() => root.unmount());
    host.remove();
    await signOut();
    mode = "hold";
    viewer = "Jerry";
    await act(async () => { auth.signedIn(user("Jerry")); });
    await render();
    expect(host.textContent).not.toContain("(you)");
    expect(host.querySelector(".skel-wrap[role=status]")?.textContent).toBe("Loading…");
  });

  it("the same account gets its period and last board back at once on return", async () => {
    await signIn("Jerry");
    await render();
    const all = () => [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")].find((b) => b.textContent === "All time")!;
    await act(async () => { all().click(); });
    await settle();
    expect(host.querySelector(".lb-row.me .lb-name")?.textContent).toBe("Jerry (you)");
    act(() => root.unmount());
    host.remove();
    mode = "hold";
    await render();
    expect(all().getAttribute("aria-pressed")).toBe("true");
    expect(lbCalls().at(-1)).toBe("/api/leaderboard?period=all");
    expect(host.querySelector(".lb-row.me .lb-name")?.textContent).toBe("Jerry (you)");
    expect(host.querySelector(".lb-note[role=status]")).toBeNull();
  });

  it("signing out keeps the chosen period but forgets the board", async () => {
    await signIn("Jerry");
    await render();
    const all = () => [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")].find((b) => b.textContent === "All time")!;
    await act(async () => { all().click(); });
    await settle();
    act(() => root.unmount());
    host.remove();
    await signOut();
    mode = "hold";
    await render();
    expect(all().getAttribute("aria-pressed")).toBe("true");
    expect(host.textContent).not.toContain("(you)");
  });
});

describe("rows and the top three", () => {
  it("ends each row in its rating, with no places moved this week", async () => {
    await render();
    const listed = [...host.querySelectorAll(".lb-list")[0].querySelectorAll(".lb-row")];
    expect(listed.map((r) => r.lastElementChild?.className)).toEqual(["lb-rating", "lb-rating", "lb-rating", "lb-rating"]);
    expect(listed[0].textContent).toBe("1SShrewd51,712");
    expect(host.querySelector(".lb-pin .lb-row")?.lastElementChild?.className).toBe("lb-rating");
    expect(host.textContent).not.toMatch(/[\u25B2\u25BC]|places? this week/);
  });

  it("puts the top three's ranks on gold, silver and bronze discs", async () => {
    await render();
    const ranks = [...host.querySelectorAll(".lb-list")[0].querySelectorAll(".lb-rank")];
    expect(ranks.map((r) => r.className)).toEqual(
      ["lb-rank top medal-1", "lb-rank top medal-2", "lb-rank top medal-3", "lb-rank"]);
  });
});

describe("an empty week", () => {
  const emptyWeek = () => {
    const base = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("period=week")) {
        calls.push(url);
        return { status: 200, json: async () => ({ ...week, players: [], me: null }) } as Response;
      }
      return base(input);
    }) as typeof fetch;
  };

  it("opens on All time when nobody has played this week", async () => {
    emptyWeek();
    await render();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(lbCalls()).toEqual(["/api/leaderboard?period=week", "/api/leaderboard?period=all"]);
    const pressed = [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")].find((b) => b.getAttribute("aria-pressed") === "true");
    expect(pressed?.textContent).toBe("All time");
    expect(host.querySelector(".lb-note")).toBeNull();
    expect(host.querySelectorAll(".lb-row").length).toBeGreaterThan(0);
  });

  it("stays on This week once the viewer picks it, and says so in its one line", async () => {
    emptyWeek();
    await render();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    const thisWeek = [...host.querySelectorAll<HTMLButtonElement>(".segmented-btn")].find((b) => b.textContent === "This week")!;
    await act(async () => { thisWeek.click(); await new Promise((r) => setTimeout(r, 0)); });
    expect(thisWeek.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector(".lb-note")?.textContent).toBe("Nobody has played a ranked round this week yet.");
  });
});
