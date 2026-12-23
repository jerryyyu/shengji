// Restore purchases answers every time, on its one status line, in each language.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import CollectionPage from "../components/CollectionPage";
import { setLanguageChoice } from "../i18n";
import type { SignedTransaction } from "./storeKit";

vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

const PRODUCTS = ["companion.lamb", "companion.panda", "board.newyear", "board.koi", "companion.dragon"].map((p) => `com.jerryyu.shengji.${p}`);
const user: AuthUser = {
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [], linked: true,
  store_token: "11111111-1111-4111-8111-111111111111", features: { collection: true, store: true, boards: true } };
const HELD = "Your Apple ID already bought this for another account. Sign in to that account to use it.";
const RESTORED = "Purchases restored.";
/** The server's answer to each purchase found, in order: granted, or the refusal's status and reason. */
type Answer = "granted" | [number, string?];
const HELD_BY: Answer = [409, "held_by_other"];
let found: Answer[];
const plugin = {
  products: async ({ ids }: { ids: string[] }) => ({ products: ids.map((id) => ({ id, displayName: id, displayPrice: "$3.99" })) }),
  purchase: vi.fn(), finish: vi.fn(async () => ({ finished: true })),
  storefront: async () => ({ countryCode: "USA" }), pending: async () => ({ transactions: [] }),
  addListener: async () => ({ remove: () => {} }),
  restore: vi.fn(async (): Promise<unknown> => ({
    transactions: found.map((_, i) => ({ jws: String(i), productId: PRODUCTS[i], transactionId: String(i) })) })),
};
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const line = () => host.querySelector(".coll-grid-status")?.textContent;
const restore = async () => {
  await act(async () => { host.querySelector<HTMLButtonElement>(".coll-restore")?.click(); });
  await settle();
};

beforeEach(async () => {
  plugin.finish.mockClear();
  let owned = user;
  vi.stubGlobal("Capacitor", {
    isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "ShengjiStore", registerPlugin: () => plugin });
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url !== "/api/store/verify") return Response.json(owned);
    const at = Number(JSON.parse(String(init?.body)).jws);
    const answer = found[at];
    if (answer !== "granted") return Response.json({ detail: answer[1] }, { status: answer[0] });
    owned = { ...owned, products: [...owned.products ?? [], PRODUCTS[at]] };
    return Response.json(owned);
  });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  auth.signedIn(user);
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  setLanguageChoice("system");
});

it.each<[string, Answer[], string]>([
  ["everything restored", ["granted", "granted"], RESTORED],
  ["nothing to restore", [], "No purchases to restore."],
  ["this account's own restored, and three that another account holds", ["granted", "granted", HELD_BY, HELD_BY, HELD_BY], HELD],
  ["another account's first, then its own", [HELD_BY, "granted"], HELD],
  ["one that may pass later", ["granted", [503]], "Couldn't restore purchases."],
  ["one that may pass later and one another account holds", [HELD_BY, [503]], "Couldn't restore purchases."],
  ["its own restored, and one refunded", ["granted", [409, "revoked"]], RESTORED],
  ["one refunded alone", [[409, "revoked"]], "This purchase was refunded."],
])("%s", async (_what, answers, said) => {
  found = answers;
  await restore();
  expect(line()).toBe(said);
});

it.each([["zh-Hans", "购买已恢复。", "没有可恢复的购买。"], ["zh-Hant", "已回復購買項目。", "沒有可回復的購買項目。"]] as const)("in %s", async (language, restored, none) => {
  setLanguageChoice(language);
  found = ["granted"];
  await restore();
  expect(line()).toBe(restored);
  found = [];
  await restore();
  expect(line()).toBe(none);
});

it.each<[string, unknown, string[]]>([
  ["no list", {}, []],
  ["no answer", undefined, []],
  ["a list that is not one", { transactions: "none" }, []],
  ["one purchase, and one with no signature", { transactions: [{ jws: "0", productId: PRODUCTS[0], transactionId: "0" }, { productId: PRODUCTS[1], transactionId: "1" }] }, ["0"]],
  ["one that cannot be read, then another account's", { transactions: [null, { jws: "1", productId: PRODUCTS[1], transactionId: "1" }] }, ["1"]],
])("the App Store answering with %s is a failure, and what can be read is still handed over", async (_what, answer, settled) => {
  found = ["granted", HELD_BY];
  plugin.restore.mockResolvedValueOnce(answer);
  await restore();
  expect(line()).toBe("Couldn't restore purchases.");
  expect(plugin.finish.mock.calls).toEqual(settled.map((transactionId) => [{ transactionId }]));
});

it("the App Store refusing the restore says it failed", async () => {
  plugin.restore.mockRejectedValueOnce(new Error("restore failed"));
  await restore();
  expect(line()).toBe("Couldn't restore purchases.");
});

it("the answer is that account's: another one signed in does not see it, nor one still on its way", async () => {
  found = [HELD_BY];
  await restore();
  expect(line()).toBe(HELD);
  await act(async () => { auth.signedIn({ ...user, email: "kim@x" }); });
  await settle();
  expect(line()).toBe("");
  let answer: (r: { transactions: SignedTransaction[] }) => void = () => {};
  plugin.restore.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
  await restore();
  await act(async () => { auth.signedIn(user); });
  await act(async () => { answer({ transactions: [] }); });
  await settle();
  expect(line()).toBe("");
});
