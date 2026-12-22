// The board on the account: put in use at once and stored, put back when the
// server refuses it; and which products the store asks StoreKit to price.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import { putBoard, refreshAccount } from "../companion/writes";
import { useShop } from "../store/shop";
import { OWN_BOARD_KEY, ownBoard } from "./own";
import { BOARD_PRODUCTS } from "./registry";

vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const NEWYEAR = "com.jerryyu.shengji.board.newyear";
const account = (board = "classic", features: object = { collection: true, store: true, boards: true }) => ({
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain",
  products: [NEWYEAR], features, ...(board ? { board } : {}) });
let puts: unknown[];
let answer: () => { status: number; body: unknown };

beforeEach(() => {
  localStorage.clear();
  puts = [];
  globalThis.fetch = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PUT") puts.push(JSON.parse(String(init.body)));
    const { status, body } = answer();
    return { status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
});
afterEach(() => { delete (window as unknown as { Capacitor?: unknown }).Capacitor; });

describe("putting a board in use", () => {
  it("draws it at once, sends only the board, and keeps it on the device", async () => {
    auth.signedIn(account());
    answer = () => ({ status: 200, body: account("newyear") });
    const done = putBoard("newyear");
    expect(ownBoard(auth.state).id).toBe("newyear");
    expect(await done).toBe(true);
    expect(puts).toEqual([{ board: "newyear" }]);
    expect(localStorage.getItem(OWN_BOARD_KEY)).toBe("newyear");
  });

  it("goes back to the confirmed board when the server refuses", async () => {
    auth.signedIn(account());
    answer = () => ({ status: 403, body: { detail: "locked" } });
    await expect(putBoard("newyear")).rejects.toThrow();
    expect(ownBoard(auth.state).id).toBe("classic");
    expect(auth.state.user?.look).toBe("bun/plain");
  });

  it("a refund or the switch turned off reaches the table with the next read", async () => {
    auth.signedIn(account("newyear"));
    answer = () => ({ status: 200, body: account("classic") });
    await refreshAccount();
    expect(ownBoard(auth.state).id).toBe("classic");
    auth.signedIn(account("newyear"));
    answer = () => ({ status: 200, body: account("", { collection: true }) });
    await refreshAccount();
    expect(ownBoard(auth.state).id).toBe("classic");
    expect(localStorage.getItem(OWN_BOARD_KEY)).toBeNull();
  });
});

describe("the products StoreKit is asked for", () => {
  async function asked(features: object): Promise<string[]> {
    const products = vi.fn(async (_: { ids: string[] }) => ({ products: [] }));
    const plugin = { products, purchase: async () => ({ status: "cancelled" }), storefront: async () => ({ countryCode: "USA" }), pending: async () => ({ transactions: [] }),
      addListener: async () => ({ remove: () => {} }) };
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true, isPluginAvailable: () => true, registerPlugin: () => plugin };
    auth.signedIn(account("classic", features));
    const root = createRoot(document.createElement("div"));
    const Shop = () => { useShop(); return null; };
    await act(async () => { root.render(<Shop />); });
    await vi.waitFor(() => expect(products).toHaveBeenCalled());
    act(() => root.unmount());
    return products.mock.calls[0][0].ids;
  }

  it("name no board for an account not shown the boards", async () => {
    const off = await asked({ collection: true, store: true });
    expect(off.some((id) => id.includes(".board."))).toBe(false);
    expect(await asked({ collection: true, store: true, boards: true })).toEqual([...off, ...BOARD_PRODUCTS]);
  });
});
