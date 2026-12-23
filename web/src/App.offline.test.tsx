// Offline is a state of the Play tab: Casual only, Ranked, Duo and the code
// box disabled, a grey "Offline" line, and a Play that opens your table with
// three bots on this device, through the real in-page server. The page goes
// offline and back in place: the socket swaps servers, nothing reloads or
// navigates (the app's bundled page, which has no game server, loads the live
// site to go online). An offline game stays offline until you leave it; then
// Play is online again if the network is up. Only the iOS app offers this
// (window.Capacitor present): in a browser no Play offline entry shows and the
// on-device server is never loaded.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  sent: { type: string }[] = [];
  readyState = 0;
  constructor() { FakeWS.all.push(this); }
  send(raw: string) { this.sent.push(JSON.parse(raw)); }
  open() { this.readyState = 1; this.onopen?.(); }
  close() { this.readyState = 3; this.onclose?.(); }
}
const latestWS = () => FakeWS.all[FakeWS.all.length - 1];

let host: HTMLDivElement;
let assign: ReturnType<typeof vi.fn>;
let reload: ReturnType<typeof vi.fn>;
let pushState: ReturnType<typeof vi.spyOn>;
let root: ReturnType<typeof createRoot>;
let netUp = true;
const realLocation = window.location;
const realFetch = globalThis.fetch;
let fetched: string[];
function at(search: string, protocol = "http:") {
  Object.defineProperty(window, "location", { configurable: true,
    value: { ...realLocation, search, protocol, pathname: "/", hash: "", assign: (assign = vi.fn()), reload: (reload = vi.fn()) } });
}
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  netUp = true;
  FakeWS.all = [];
  (globalThis as unknown as { WebSocket: unknown }).WebSocket = FakeWS;
  pushState = vi.spyOn(window.history, "pushState");
  Object.defineProperty(navigator, "onLine", { configurable: true, get: () => netUp });
  (window as unknown as { AudioContext: unknown }).AudioContext = class {
    state = "running";
    resume() { return Promise.resolve(); }
  };
  at("?offline=1&table=1");
  inApp();
  fetched = [];
  globalThis.fetch = vi.fn((input: RequestInfo | URL) => {
    fetched.push(String(input));
    return Promise.reject(new Error("no network in this test"));
  }) as typeof fetch;
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { (this as HTMLDialogElement).setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { (this as HTMLDialogElement).removeAttribute("open"); } });
  vi.resetModules();
});
afterEach(async () => {
  act(() => root.unmount());
  // The on-device socket and its server's bots run on the host's timers,
  // which outlive this file's DOM: end the connection, then nothing it
  // started may open.
  const { conn } = await import("./ws");
  conn.stop();
  await vi.dynamicImportSettled();
  await new Promise((r) => setTimeout(r, 0));
  expect(conn.status).toBe("closed");
  host.remove();
  Object.defineProperty(window, "location", { configurable: true, value: realLocation });
  Reflect.deleteProperty(navigator, "onLine");
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  globalThis.fetch = realFetch;
  sessionStorage.clear();
  pushState.mockRestore();
});

/** The page runs inside the iOS app's WebView: its bridge is injected and
 *  every plugin call resolves to nothing. */
function inApp() {
  (window as unknown as { Capacitor: unknown }).Capacitor = {
    isNativePlatform: () => true,
    registerPlugin: () => new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
  };
}

/** A browser: no bridge. */
function inBrowser() {
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
}

/** Nothing reloaded or navigated the page. */
function expectNoReload() {
  expect(assign).not.toHaveBeenCalled();
  expect(reload).not.toHaveBeenCalled();
  expect(pushState).not.toHaveBeenCalled();
}

async function until(check: () => boolean, ms = 5000): Promise<void> {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) throw new Error("timed out");
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
}

async function mount(name = "Cheerful Tractor", offline = true) {
  const { OFFLINE, saveName } = await import("./ws");
  expect(OFFLINE).toBe(offline);
  saveName(name);
  const { default: App } = await import("./App");
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root.render(<App />));
}

const button = (label: string) =>
  [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label);
const panel = () => host.querySelector(".tp-offline");

async function startGame() {
  await until(() => panel() !== null && button("Start")?.disabled === false);
  act(() => button("Start")!.click());
  await until(() => host.querySelector(".table-screen") !== null);
}

async function leaveGame() {
  act(() => host.querySelector<HTMLButtonElement>(".hud-more-btn")!.click());
  act(() => host.querySelector<HTMLButtonElement>(".hud-menu-row.leave")!.click());
  act(() => host.querySelector<HTMLButtonElement>(".leave-sheet-leave")!.click());
  await until(() => host.querySelector(".table-screen") === null);
}

function expectOfflinePlayTab() {
  expect(host.querySelector(".play-offline")).not.toBeNull();
  expect(button("Ranked")!.disabled).toBe(true);
  expect(button("Casual")!.getAttribute("aria-pressed")).toBe("true");
  expect(button("Duo")!.disabled).toBe(true);
  expect(button("Join")!.disabled).toBe(true);
  expect(host.querySelector<HTMLInputElement>(".room-input")!.disabled).toBe(true);
  expect(host.querySelector(".play-presence.offline")!.textContent).toBe("Offline");
}

it("in the app with no network at launch, Play shows its offline state and deals nothing by itself", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  expectOfflinePlayTab();
  await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
  expect(host.querySelector(".table-screen")).toBeNull();
  expect(panel()).toBeNull();
  expect(assign).not.toHaveBeenCalled();
});

it("Play opens your table with three bots, marked Offline, and Start deals under the saved name", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  act(() => button("Play")!.click());
  // Offline is the mode tag above the title, not a status line
  expect(panel()!.querySelector(".tp-tag")!.textContent).toBe("Offline");
  expect(panel()!.querySelector(".tp-tag + .tp-title")).not.toBeNull();
  expect(panel()!.querySelector(".tp-line")).toBeNull();
  expect(panel()!.querySelector(".tp-title")!.textContent).toBe("You and 3 bots");
  expect(panel()!.querySelectorAll(".tp-seat.bot").length).toBe(3);
  // the table's chat row is in its place, greyed: chat needs the server
  const chat = panel()!.querySelector<HTMLButtonElement>(".tp-chat")!;
  expect(chat.disabled).toBe(true);
  expect(chat.getAttribute("aria-label")).toBe("Chat needs a connection");
  await startGame();
  expect(host.querySelector(".lobby-screen")).toBeNull();
  // offline is plain from the screen: no mode in the header, none in ⋯
  expect(host.querySelector(".hud-bar")!.textContent).not.toMatch(/Ranked|Casual/);
  expect(host.querySelector(".hud-menu-mode")).toBeNull();
  expect(host.textContent).toContain("Cheerful Tractor");
  expect(host.querySelectorAll(".opponent").length).toBe(3);
  expect(assign).not.toHaveBeenCalled();
});

it("switching Nearby off keeps the solo panel, but leaving a hosted game returns to Play", async () => {
  netUp = false;
  const { setNearbyGateForTests } = await import("./nearbyGate");
  const { setNearbyTransportForTests } = await import("./offline/server");
  const { FakeTransport } = await import("./offline/server/nearby/transport");
  const { realClock } = await import("./offline/server/clock");
  setNearbyTransportForTests(new FakeTransport(realClock));
  await setNearbyGateForTests({ reviewed: true });
  await mount();
  const toggle = () => act(() => button("Nearby")!.click());
  await until(() => button("Start")?.disabled === false);
  toggle();
  await until(() => !!button("Start with bots"));
  toggle();
  await until(() => button("Start")?.disabled === false);
  expect(panel()).not.toBeNull();
  toggle();
  await until(() => !!button("Start with bots"));
  act(() => button("Start with bots")!.click());
  await until(() => !!host.querySelector(".table-screen"));
  await leaveGame();
  expect(panel()).toBeNull();
  expect(host.querySelector(".play-offline")).not.toBeNull();
  expectNoReload();
});

it("Start sends one create_room with start, and the local server deals it", async () => {
  await mount();
  const { conn } = await import("./ws");
  const send = vi.spyOn(conn, "send");
  await startGame();
  const sent = send.mock.calls.map(([m]) => m).filter((m) => m.type !== "ping");
  expect(sent).toEqual([{ type: "create_room", name: "Cheerful Tractor", start: true, bot_level: "standard" }]);
  expect(host.querySelectorAll(".opponent").length).toBe(3);
  send.mockRestore();
});

it("the table's Bots row starts at Standard, and Start takes the level you pick", async () => {
  await mount();
  await until(() => panel() !== null);
  const bots = panel()!.querySelector<HTMLSelectElement>("select[aria-label='Bots']")!;
  expect(bots.value).toBe("standard");
  expect([...bots.options].map((o) => o.textContent)).toEqual(["Beginner", "Standard", "Advanced"]);
  // the only setting row: an offline table has no Starting level
  expect(panel()!.querySelectorAll(".tp-set").length).toBe(1);
  const { conn } = await import("./ws");
  const send = vi.spyOn(conn, "send");
  act(() => {
    bots.value = "advanced";
    bots.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(panel()!.querySelector<HTMLSelectElement>("select[aria-label='Bots']")!.value).toBe("advanced");
  await startGame();
  const sent = send.mock.calls.map(([m]) => m).filter((m) => m.type !== "ping");
  expect(sent).toEqual([{ type: "create_room", name: "Cheerful Tractor", start: true, bot_level: "advanced" }]);
  // the next table opens at the level picked last
  const { offlineGame } = await import("./components/offlineGame");
  expect(offlineGame.botLevel).toBe("advanced");
  send.mockRestore();
});

it("a browser sent to play offline opens straight at the offline table", async () => {
  await mount();
  await until(() => panel() !== null);
  expect(host.querySelector(".table-screen")).toBeNull();
  expect(assign).not.toHaveBeenCalled();
});

it("the network coming back mid-game changes nothing, and ⋯ has no Play online", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  act(() => button("Play")!.click());
  await startGame();
  netUp = true;
  await act(async () => { window.dispatchEvent(new Event("online")); });
  await act(async () => { await new Promise((r) => setTimeout(r, 200)); });
  expect(host.querySelector(".table-screen")).not.toBeNull();
  expect(assign).not.toHaveBeenCalled();
  act(() => host.querySelector<HTMLButtonElement>(".hud-more-btn")!.click());
  expect([...host.querySelectorAll(".hud-menu-row")].map((r) => r.textContent)).not.toContain("Play online");
});

it("leaving the offline game in the app with the network up goes back to the online Play tab", async () => {
  at("", "capacitor:");
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  // a launch whose live site did not load stays here: the shell would only bring this page back
  expect(assign).not.toHaveBeenCalled();
  act(() => button("Play")!.click());
  await startGame();
  await leaveGame();
  await until(() => assign.mock.calls.length > 0);
  expect(assign).toHaveBeenCalledWith("https://playshengji.com/");
  expect(assign).toHaveBeenCalledTimes(1);
});

it("with no network, leaving keeps the offline Play tab until the network is back", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  act(() => button("Play")!.click());
  await startGame();
  await leaveGame();
  await until(() => host.querySelector(".play-offline") !== null);
  expectOfflinePlayTab();
  expect(panel()).toBeNull();
  expect(assign).not.toHaveBeenCalled();
  netUp = true;
  await act(async () => { window.dispatchEvent(new Event("online")); });
  expect(assign).toHaveBeenCalledWith("https://playshengji.com/");
});

/** An online page's Play tab, its socket to the game server open. */
async function mountOnline() {
  at("");
  await mount("Cheerful Tractor", false);
  act(() => latestWS().open());
  await until(() => host.querySelector(".play-tab") !== null);
  expect(host.querySelector(".play-offline")).toBeNull();
}

const playOfflineLink = () =>
  [...host.querySelectorAll<HTMLButtonElement>(".howto-entry button")].find((b) => b.textContent === "Play offline");

it("Play offline on an online page opens the same Play page with the offline panel, with no reload", async () => {
  await mountOnline();
  const playTab = host.querySelector(".play-tab");
  const network = latestWS();
  act(() => playOfflineLink()!.click());
  await until(() => panel() !== null && button("Start")?.disabled === false);
  // the same Play page, not a page of its own: its screen element stayed mounted
  expect(host.querySelector(".play-tab")).toBe(playTab);
  expect(host.querySelector(".play-tab.play-offline")).not.toBeNull();
  expect(host.querySelector(".app.offline")).not.toBeNull();
  expect(button("Ranked")!.disabled).toBe(true);
  expect(playOfflineLink()).toBeUndefined();
  expectNoReload();
  // the game server's socket was closed and hears nothing from the offline table
  expect(network.readyState).toBe(3);
  const sentBefore = network.sent.length;
  await startGame();
  expect(host.querySelectorAll(".opponent").length).toBe(3);
  expect(network.sent.length).toBe(sentBefore);
  expect(FakeWS.all.length).toBe(1);
  expectNoReload();
});

it("on a page that went offline, the network coming back mid-game changes nothing", async () => {
  await mountOnline();
  act(() => playOfflineLink()!.click());
  await startGame();
  netUp = true;
  await act(async () => {
    window.dispatchEvent(new Event("online"));
    window.dispatchEvent(new Event("pageshow"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
  expect(host.querySelector(".table-screen")).not.toBeNull();
  expect(FakeWS.all.length).toBe(1);
  expectNoReload();
});

it("leaving the offline game goes back to the online Play tab in place and reconnects to the game server", async () => {
  await mountOnline();
  act(() => playOfflineLink()!.click());
  await startGame();
  await leaveGame();
  await until(() => FakeWS.all.length === 2);
  expectNoReload();
  act(() => latestWS().open());
  await until(() => host.querySelector(".play-tab") !== null && host.querySelector(".play-offline") === null);
  expect(host.querySelector(".app.offline")).toBeNull();
  expect(panel()).toBeNull();
  expect(playOfflineLink()).not.toBeUndefined();
  // a fresh online socket: no room to resume, nothing of the offline game sent
  expect(latestWS().sent.filter((m) => m.type !== "ping")).toEqual([]);
  await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
  expect(host.querySelector(".table-screen")).toBeNull();
  expectNoReload();
});

it("Leave on the offline table before Start puts online Play back in place", async () => {
  await mountOnline();
  act(() => playOfflineLink()!.click());
  await until(() => panel() !== null);
  act(() => button("Leave")!.click());
  expect(panel()).toBeNull();
  await until(() => FakeWS.all.length === 2);
  act(() => latestWS().open());
  await until(() => host.querySelector(".play-offline") === null);
  expectNoReload();
});

it("cancelling Start before its local room reply sends nothing to a later online room", async () => {
  await mountOnline();
  act(() => playOfflineLink()!.click());
  await until(() => panel() !== null && button("Start")?.disabled === false);
  // The local server answers create_room on a timer. Leave while that reply
  // is still pending, then return to the remote transport.
  act(() => button("Start")!.click());
  act(() => button("Leave")!.click());
  await until(() => FakeWS.all.length === 2);
  const remote = latestWS();
  act(() => remote.open());
  await until(() => host.querySelector(".play-offline") === null);

  act(() => remote.onmessage?.({ data: JSON.stringify({
    type: "room", room: "WXYZ", you: 0, host: 0, start_level: "2",
    players: [{ seat: 0, name: "Cheerful Tractor", is_bot: false, connected: true }],
  }) }));
  expect(remote.sent.filter((m) => m.type === "add_bot" || m.type === "start_game")).toEqual([]);
});

it("a page opened offline in a browser goes online in place once its table is left", async () => {
  await mount();
  await until(() => panel() !== null);
  act(() => button("Leave")!.click());
  await until(() => FakeWS.all.length === 1);
  act(() => latestWS().open());
  await until(() => host.querySelector(".play-offline") === null);
  expectNoReload();
});

it("an offline game never reaches the server, so Me's stats (server-only) do not count it", async () => {
  await mountOnline();
  const network = latestWS();
  act(() => playOfflineLink()!.click());
  const fetchedBefore = fetched.length;
  await startGame();
  await leaveGame();
  await until(() => FakeWS.all.length === 2);
  // stats, saved games and telemetry all go through /api or the game server's
  // socket; the offline game reached neither. The sign-in config, unread on
  // this networkless page, is asked again when the game server's socket opens.
  expect(fetched.slice(fetchedBefore).filter((u) => u.includes("/api/") && u !== "/api/auth/config")).toEqual([]);
  expect(network.sent.map((m) => m.type)).not.toContain("create_room");
  expect(latestWS().sent).toEqual([]);
});

it("when the network is lost on the Play tab, Play there opens the offline table in place", async () => {
  await mountOnline();
  const playTab = host.querySelector(".play-tab");
  netUp = false;
  act(() => latestWS().close());
  // the Play tab greys in place once the connection has stayed down
  await until(() => host.querySelector(".play-offline") !== null, 8000);
  expect(host.querySelector(".play-presence.offline")!.textContent).toBe("Offline");
  const sockets = FakeWS.all.length;
  act(() => button("Play")!.click());
  await until(() => panel() !== null && button("Start")?.disabled === false);
  expect(host.querySelector(".play-tab")).toBe(playTab);
  expectNoReload();
  await startGame();
  expect(FakeWS.all.length).toBe(sockets);
}, 15000);

it("cancelling Start before its room comes back, with no network, deals no game", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  act(() => button("Play")!.click());
  await until(() => panel() !== null && button("Start")?.disabled === false);
  act(() => button("Start")!.click());
  act(() => button("Leave")!.click());
  expect(panel()).toBeNull();
  await act(async () => { await new Promise((r) => setTimeout(r, 500)); });
  expect(host.querySelector(".table-screen")).toBeNull();
  expectOfflinePlayTab();
  // Play opens a fresh table, and its Start still deals
  act(() => button("Play")!.click());
  await startGame();
});

/** React's generated ids, renumbered by first appearance, one tag per line. */
function markup(el: Element | null): string {
  const seen = new Map<string, string>();
  return (el?.outerHTML ?? "").replace(/«[^»]+»|:r[0-9a-z]+:|_r_[0-9a-z]+_/g, (id) => {
    if (!seen.has(id)) seen.set(id, `«id${seen.size}»`);
    return seen.get(id)!;
  }).replace(/<img class="portrait"[^>]*>/g, '<img class="portrait">').replace(/></g, ">\n<");
}

it("the offline Play block and its table, as drawn", async () => {
  at("", "capacitor:");
  netUp = false;
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  // the controls between the chip and How to play
  const side = host.querySelector(".play-side")!;
  const controls = [".play-mode", ".play-ranked-row", ".play-presence", ".join-row"]
    .map((s) => markup(side.querySelector(s))).join("\n");
  expect(controls).toMatchSnapshot();
  act(() => button("Play")!.click());
  await until(() => panel() !== null && button("Start")?.disabled === false);
  expect(markup(panel())).toMatchSnapshot();
  act(() => button("Start")!.click());
  // Start pressed, its room not back yet
  expect(markup(panel())).toMatchSnapshot();
  act(() => button("Leave")!.click());
});

/** A browser's Play tab, its socket open: the web build has no offline play. */
async function mountWeb() {
  inBrowser();
  at("");
  await mount("Cheerful Tractor", false);
  act(() => latestWS().open());
  await until(() => host.querySelector(".play-tab") !== null);
}

/** Every dynamic import of the on-device server goes through this mock, so
 *  a test can see whether a page loaded it. */
async function watchOfflineServer(): Promise<{ loaded: boolean }> {
  // an earlier test's page may still have its idle-time load queued
  await act(async () => { await new Promise((r) => setTimeout(r, 2100)); });
  // what it loaded was read at that page's address, not this test's
  vi.resetModules();
  const seen = { loaded: false };
  const real = await vi.importActual<typeof import("./offline/server")>("./offline/server");
  vi.doMock("./offline/server", () => { seen.loaded = true; return real; });
  return seen;
}

it("in a browser the Play tab shows How to play and the Guides link, with no Play offline", async () => {
  await mountWeb();
  const links = [...host.querySelectorAll(".howto-entry button")].map((b) => b.textContent);
  expect(links).toEqual(["How to play"]);
  expect(host.querySelector(".howto-entry")?.textContent).toBe("How to play·Guides");
  expect(host.querySelectorAll(".howto-sep")).toHaveLength(1);
  expect(host.textContent).not.toMatch(/Play offline/);
});

it("in the app the Play tab still shows How to play · Play offline", async () => {
  await mountOnline();
  const links = [...host.querySelectorAll(".howto-entry button")].map((b) => b.textContent);
  expect(links).toEqual(["How to play", "Play offline"]);
});

it("a browser never loads the on-device server, connected and idle or with the connection lost", async () => {
  const server = await watchOfflineServer();
  const idle = vi.fn((cb: () => void) => cb());
  (globalThis as { requestIdleCallback?: unknown }).requestIdleCallback = idle;
  try {
    await mountWeb();
    await act(async () => { await new Promise((r) => setTimeout(r, 100)); });
    netUp = false;
    act(() => latestWS().close());
    // past the stall: the Play tab keeps its own controls, disabled, and offers no bots
    await act(async () => { await new Promise((r) => setTimeout(r, 4500)); });
    expect(host.querySelector(".play-offline")).toBeNull();
    expect(host.querySelector(".play-presence.offline")).toBeNull();
    expect(host.textContent).not.toMatch(/Play offline/);
    const play = button("Play");
    if (play) {
      expect(play.disabled).toBe(true);
      act(() => play.click());
    }
    expect(panel()).toBeNull();
    expect(server.loaded).toBe(false);
  } finally {
    delete (globalThis as { requestIdleCallback?: unknown }).requestIdleCallback;
    vi.doUnmock("./offline/server");
  }
}, 15000);

it("in the app the on-device server loads once the page is connected and idle", async () => {
  const server = await watchOfflineServer();
  const idle = vi.fn((cb: () => void) => cb());
  (globalThis as { requestIdleCallback?: unknown }).requestIdleCallback = idle;
  try {
    await mountOnline();
    await until(() => server.loaded);
  } finally {
    delete (globalThis as { requestIdleCallback?: unknown }).requestIdleCallback;
    vi.doUnmock("./offline/server");
  }
});

it("How to play's practice round offline deals under a signed-in account's own name, as Start does", async () => {
  // the app with no network, How to play's last step in view
  at("", "capacitor:");
  netUp = false;
  Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, hash: "#/howto/10" } });
  const { auth } = await import("./auth");
  auth.state = { status: "in", clientId: "cid", user: {
    name: "Jerry Yu", email: "j@x", picture: null, display_name: "Jerry", name_shown: "Jerry" } };
  // an old guest name is still saved on this device
  await mount("Old Guest");
  const { conn } = await import("./ws");
  const send = vi.spyOn(conn, "send");
  const practice = () => button("Play a practice round");
  await until(() => practice() !== undefined && conn.status === "open");
  act(() => practice()!.click());
  // this test's location is a plain object, so the guide's close is told by hand
  act(() => {
    (window.location as { hash: string }).hash = "";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await until(() => host.querySelector(".table-screen") !== null);
  const sent = send.mock.calls.map(([m]) => m).filter((m) => m.type === "create_room");
  expect(sent).toEqual([{ type: "create_room", name: "Jerry", start: true, bot_level: "beginner" }]);
  send.mockRestore();
});

it("a launch restore finishing after Play offline keeps the seated local socket", async () => {
  Object.assign(window, { Capacitor: {
    isNativePlatform: () => true,
    getPlatform: () => "ios",
    isPluginAvailable: (name: string) => name === "ShengjiKeychain",
    registerPlugin: (name: string) => name === "ShengjiKeychain" ? { get: async () => ({ value: "kept" }) }
      : new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
  } });
  let restore!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => { restore = resolve; });
  let requested = false;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === "/api/auth/config") return Response.json({ google_client_id: null, device_accounts: true });
    if (String(input) === "/api/auth/device") { requested = true; return pending; }
    return new Response(null, { status: 404 });
  });
  await mountOnline();
  await until(() => requested);
  act(() => playOfflineLink()!.click());
  await startGame();
  const { conn } = await import("./ws");
  const { auth } = await import("./auth");
  const seated = conn.generation;
  await act(async () => {
    restore(Response.json({ user: { name: "Jo", display_name: "Jo", name_shown: "Jo",
      email: "", picture: null, rounds_played: 3, linked: false } }));
    await auth.init();
  });
  expect(auth.state.status).toBe("in");
  expect(conn.status).toBe("open");
  expect(conn.generation).toBe(seated);
  expect(auth.isReopening()).toBe(false);
  await leaveGame();
  await until(() => FakeWS.all.length === 2);
  act(() => latestWS().open());
  expect(auth.state.status).toBe("in");
  expectNoReload();
});

it("the app's bundled page shows the companion and ring its account last had, and no Collection tab", async () => {
  localStorage.setItem("shengji.ownLook", "chick/yellow");
  localStorage.setItem("shengji.ownBoard", "koi");
  at("", "capacitor:");
  await mount();
  await until(() => host.querySelector(".play-offline") !== null);
  expect([...host.querySelectorAll(".tabbar button, .tabbar a")].map((b) => b.textContent)).not.toContain("Collection");
  act(() => button("Play")!.click());
  await until(() => panel() !== null);
  expect(panel()!.querySelector(".tp-seat.you .portrait")?.getAttribute("data-look")).toBe("chick/yellow");
  await until(() => panel()!.querySelector(".tp-seat.you .ring") !== null);
  expect(panel()!.querySelector<SVGElement>(".tp-seat.you .ring")!.dataset["ring"]).toBe("koi");
});
