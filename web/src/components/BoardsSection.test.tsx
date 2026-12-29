// The Collection's boards: hidden without the switch; on it, what is owned,
// sold and coming, and the one button's Use, Buy and Sign in to use.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import { BOARDS, productOf } from "../boards/registry";
import { forgetDeliveries } from "../store/shop";
import { clearToast, currentToast } from "../toast";
import CollectionPage from "./CollectionPage";

vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const NEWYEAR = "com.jerryyu.shengji.board.newyear";
const WINTER = "com.jerryyu.shengji.board.winter";
const user = (over: Partial<AuthUser> = {}): AuthUser => ({
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [], board: "classic",
  store_token: "11111111-1111-4111-8111-111111111111", features: { collection: true, store: true, boards: true }, ...over });
const plugin = {
  products: async ({ ids }: { ids: string[] }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }),
  purchase: async () => ({ status: "purchased", jws: "a.b.c", productId: NEWYEAR }),
  storefront: async () => ({ countryCode: "USA" }), pending: async () => ({ transactions: [] }),
  addListener: async () => ({ remove: () => {} }), finish: async () => ({ finished: true }),
};
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let server: AuthUser;
let puts: unknown[];

beforeEach(() => {
  localStorage.clear();
  forgetDeliveries();
  puts = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT") { puts.push(JSON.parse(String(init.body))); server = { ...server, ...JSON.parse(String(init.body)) }; }
    if (url === "/api/store/verify") server = { ...server, products: [NEWYEAR] };
    return { status: 200, json: async () => server } as Response;
  }) as unknown as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
});

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
async function draw(u: AuthUser, native = true) {
  if (native) {
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "ShengjiStore", registerPlugin: () => plugin };
  }
  server = u;
  auth.signedIn(u);
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
}
const press = async (text: string) => {
  await act(async () => { [...host.querySelectorAll("button")].find((b) => (b.querySelector(".coll-tile-name") ?? b).textContent?.startsWith(text))!.click(); });
  await settle();
};
/** Opens Boards, whose section loads on its first showing. */
const openBoards = async () => {
  await press("Tables");
  await vi.waitFor(async () => { await settle(); expect(host.querySelector(".board-stage")).not.toBeNull(); });
};
const tiles = (sel: string) => [...host.querySelectorAll(`${sel} .coll-tile`)].map((b) => `${b.querySelector(".coll-tile-name")!.textContent}${b.querySelector(".coll-tile-sub")?.textContent ?? ""}`);
const status = () => host.querySelector(".coll-status")?.textContent;
const button = () => host.querySelector(".coll-use")?.textContent ?? null;

/** The boards not owned, as their tiles read where none is sold: none without its art. */
const PAID_SOON = ["Winter Pines", "New Year Courtyard", "Night Market", "Koi Garden"].map((name) => `${name}Coming soon`);
/** The boards on sale after New Year Courtyard, as their tiles read. */
const OTHERS = BOARDS.filter((b) => productOf(b) !== null && b.id !== "newyear" && b.id !== "parlour").map((b) => `${b.names.en}$3.99`);

describe("the Collection's boards", () => {
  it("are not mentioned to an account not shown them", async () => {
    await draw(user({ features: { collection: true, store: true } }));
    expect(host.querySelector(".coll-tabs")).toBeNull();
    expect(host.textContent).not.toMatch(/Tables|Courtyard/);
  });

  it("list what is owned, on sale and coming; a bought board moves into Yours and can be used", async () => {
    await draw(user());
    await openBoards();
    expect(tiles(".coll-yours")).toEqual(["Classic Felt"]);
    expect(tiles(".coll-more")).toEqual(["Winter Pines$3.99", "New Year Courtyard$3.99", ...OTHERS]);
    expect(host.textContent).not.toMatch(/Teahouse|Moon Rooftop|Ink-wash/);
    expect([status(), button()]).toEqual(["Classic Felt", "In use"]);
    await press("New Year Courtyard");
    expect([status(), button()]).toEqual(["New Year Courtyard", "Buy $3.99"]);
    await press("Buy");
    expect(tiles(".coll-yours")).toEqual(["Classic Felt", "New Year Courtyard"]);
    expect(tiles(".coll-more")).toEqual(["Winter Pines$3.99", ...OTHERS]);
    await press("Use");
    expect(puts).toEqual([{ board: "newyear" }]);
    expect(button()).toBe("In use");
    expect(tiles(".coll-yours")).toEqual(["New Year Courtyard", "Classic Felt"]);
  });

  it("where nothing can be sold a paid board is coming, with no price and nothing to press", async () => {
    await draw(user({ features: { collection: true, boards: true } }), false);
    await openBoards();
    expect(tiles(".coll-more")).toEqual(PAID_SOON);
    await press("New Year Courtyard");
    expect([status(), button()]).toEqual(["New Year Courtyard · Coming soon", "Coming soon"]);
    expect(host.querySelector<HTMLButtonElement>(".coll-use")!.disabled).toBe(true);
    expect(host.textContent).not.toContain("$");
  });

  it("a board given to the account is its own, with no Buy, waiting to be shown or not", async () => {
    for (const gift of [{ gift_waiting: "parlour" }, {}]) {
      await draw(user({ products: [WINTER], gifts: [WINTER], ...gift }));
      await openBoards();
      expect(tiles(".coll-yours")).toEqual(["Classic Felt", "Winter Pines"]);
      expect(tiles(".coll-more")).toEqual(["New Year Courtyard$3.99", ...OTHERS]);
      await press("Winter Pines");
      expect([status(), button()]).toEqual(["Winter Pines · Gift", "Use"]);
      act(() => root.unmount());
      root = createRoot(host);
    }
  });

  it("a board the server holds back is coming, with no price and no Buy, until it says otherwise", async () => {
    await draw(user({ boards_soon: ["parlour"] }));
    await openBoards();
    expect(tiles(".coll-more")).toEqual(["New Year Courtyard$3.99", ...OTHERS, "Winter PinesComing soon"]);
    await press("Winter Pines");
    expect([status(), button()]).toEqual(["Winter Pines · Coming soon", "Coming soon"]);
    expect(host.querySelector<HTMLButtonElement>(".coll-use")!.disabled).toBe(true);
    server = user();
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    await settle();
    expect([status(), button()]).toEqual(["Winter Pines", "Buy $3.99"]);
  });

  it("a guest has Classic Felt, in use, and every sold board is coming", async () => {
    auth.state = { status: "out", clientId: "cid", user: null, collection: true, boards: true };
    await act(async () => { root.render(<CollectionPage />); });
    await openBoards();
    expect(tiles(".coll-yours")).toEqual(["Classic Felt"]);
    expect(tiles(".coll-more")).toEqual(PAID_SOON);
    expect([status(), button()]).toEqual(["Classic Felt", "In use"]);
    expect(host.querySelector<HTMLButtonElement>(".coll-use")!.disabled).toBe(true);
  });

  it("a tile's tap is seen before the page goes up to the stage, once for two quick ones, and not at all on the tile selected", async () => {
    await draw(user());
    await openBoards();
    const page = host.querySelector<HTMLElement>(".coll-page")!;
    let ups = 0;
    page.scrollTo = () => { ups++; page.scrollTop = 0; };
    const wait = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
    page.scrollTop = 300;
    await press("Koi Garden");
    await press("Night Market");
    await wait(200);
    expect(ups).toBe(0);
    await wait(400);
    expect(ups).toBe(1);
    // the player scrolls it back down
    page.dispatchEvent(new Event("wheel"));
    page.scrollTop = 300;
    await press("Night Market");
    await wait(600);
    expect([ups, page.scrollTop]).toEqual([1, 300]);
    // nor when the second tap comes before the page has left for the first
    await press("Koi Garden");
    await press("Koi Garden");
    await wait(600);
    expect([ups, page.scrollTop]).toEqual([1, 300]);
  });

  it.each(["touchstart", "wheel"])("a player's own %s after picking a tile keeps the page where they have it", async (move) => {
    await draw(user());
    await openBoards();
    const page = host.querySelector<HTMLElement>(".coll-page")!;
    const ups = vi.fn();
    page.scrollTo = ups;
    page.scrollTop = 300;
    await press("Koi Garden");
    // the page's own pull to refresh reads the finger
    page.dispatchEvent(Object.assign(new Event(move, { bubbles: true }), { touches: [{ clientX: 100, clientY: 300 }] }));
    await act(async () => { await new Promise((r) => setTimeout(r, 600)); });
    expect([ups.mock.calls.length, page.scrollTop]).toEqual([0, 300]);
  });

  it("Use with no connection says so, and the board in use stays", async () => {
    await draw(user({ products: [NEWYEAR] }));
    await openBoards();
    await press("New Year Courtyard");
    clearToast();
    globalThis.fetch = vi.fn(async () => { throw new TypeError("Load failed"); }) as unknown as typeof fetch;
    await press("Use");
    expect(currentToast()?.text).toBe("Could not save: no connection.");
    expect([status(), button()]).toEqual(["Classic Felt", "In use"]);
  });

  it("a refund takes the board off the table and back on sale", async () => {
    await draw(user({ products: [NEWYEAR], board: "newyear" }));
    await openBoards();
    expect(button()).toBe("In use");
    server = user();
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    await settle();
    expect(tiles(".coll-yours")).toEqual(["Classic Felt"]);
    expect(tiles(".coll-more")).toEqual(["Winter Pines$3.99", "New Year Courtyard$3.99", ...OTHERS]);
  });

  describe("the boards still being made, their art here", () => {
    const made = BOARDS.filter((b) => b.sale === "soon");
    const [koi] = BOARDS.filter((b) => b.id === "koi");
    const NAMES = new RegExp(made.flatMap((b) => [b.names.en, b.names.zh, `board\\.${b.id}`]).join("|"));
    const before = made.map((b) => b.drawn);
    let asked: string[];
    const products = plugin.products;
    beforeEach(() => {
      for (const b of made) Object.assign(b, { drawn: koi.drawn });
      asked = [];
      plugin.products = async (q) => { asked.push(...q.ids); return products(q); };
    });
    afterEach(() => {
      made.forEach((b, n) => Object.assign(b, { drawn: before[n] }));
      plugin.products = products;
      window.location.hash = "";
    });

    it("are in nobody's Collection, by a link or as a stored choice either, and Apple is not asked for one", async () => {
      expect(made).toHaveLength(3);
      for (const { id } of made) {
        window.location.hash = `#/collection/${id}`;
        await draw(user({ board: id }));
        await openBoards();
        expect(tiles(".coll-yours")).toEqual(["Classic Felt"]);
        expect(tiles(".coll-more")).toEqual(["Winter Pines$3.99", "New Year Courtyard$3.99", ...OTHERS]);
        expect([status(), button()]).toEqual(["Classic Felt", "In use"]);
        const said = [...host.querySelectorAll("[aria-label]")].map((e) => e.getAttribute("aria-label"));
        expect([host.textContent, ...said].join()).not.toMatch(NAMES);
        expect(asked.length > 0 && asked.every((p) => !NAMES.test(p))).toBe(true);
        act(() => root.unmount());
        root = createRoot(host);
      }
    });

    it("one given to an account to look at is in Yours, with no price, and can be used; the others stay unsaid", async () => {
      await draw(user({ boards_preview: ["inkwash"] }));
      await openBoards();
      expect(tiles(".coll-yours")).toEqual(["Classic Felt", "Ink-wash Mountains"]);
      await press("Ink-wash Mountains");
      expect([status(), button()]).toEqual(["Ink-wash Mountains", "Use"]);
      await press("Use");
      expect(puts).toEqual([{ board: "inkwash" }]);
      expect(button()).toBe("In use");
      expect(host.textContent).not.toMatch(/Teahouse|Moon Rooftop/);
      expect(asked.every((p) => !NAMES.test(p))).toBe(true);
    });

    it.each([["taken back while on the stage", false, false], ["taken back while in use", true, false], ["another account's, signed in with the page open,", false, true]])("one %s leaves the stage with its tile", async (_, used, another) => {
      await draw(user({ boards_preview: ["inkwash"], ...(used ? { board: "inkwash" } : {}) }));
      await openBoards();
      await press("Ink-wash Mountains");
      const stage = () => host.querySelector(".board-stage [data-board], .board-stage .board-frame")!.getAttribute("data-board");
      expect(stage()).toBe("inkwash");
      server = user({ board: "classic", ...(another ? { name: "Bea", email: "bea@x", name_shown: "Bea" } : {}) });
      await act(async () => { if (another) auth.signedIn(server); else document.dispatchEvent(new Event("visibilitychange")); });
      await settle();
      const said = [...host.querySelectorAll("[aria-label]")].map((e) => e.getAttribute("aria-label"));
      expect([host.textContent, ...said].join()).not.toMatch(NAMES);
      expect([stage(), host.querySelector(".ring"), status(), button()]).toEqual([null, null, "Classic Felt", "In use"]);
    });
  });
});
