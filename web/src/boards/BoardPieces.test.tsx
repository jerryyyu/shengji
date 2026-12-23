// The chips under the Collection's sample table: one for each widget of the
// board, by name, each doing what a tap on the widget itself does.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import BoardsSection from "../components/BoardsSection";
import { setLanguageChoice } from "../i18n";
import type { ShopState } from "../store/shop";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

const user: AuthUser = { name: "Ann", email: "a@x", picture: null, display_name: null, name_shown: "Ann",
  look: "bun/plain", board: "classic", products: [], features: { collection: true, boards: true } };
const shop = { shown: false, prices: {}, settled: true, restore: false, inApp: false } as const satisfies ShopState;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let played: Element[];
beforeEach(async () => {
  played = [];
  Element.prototype.animate = function () { played.push(this); return { cancel: () => {} } as unknown as Animation; };
  globalThis.fetch = vi.fn(async () => ({ status: 401, json: async () => ({}) }) as Response) as typeof fetch;
  auth.signedIn(user);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await act(async () => { root.render(<BoardsSection user={user} shop={shop} onPick={() => {}} />); });
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  auth.reset();
  setLanguageChoice("en");
  Reflect.deleteProperty(Element.prototype, "animate");
});

const press = (el: HTMLElement) => act(async () => { el.click(); });
const chips = () => [...host.querySelectorAll<HTMLButtonElement>(".board-pieces .char-move")];
const names = () => chips().map((c) => c.textContent);
const view = (n: number) => press(host.querySelectorAll<HTMLElement>(".char-view .segmented-btn")[n]);
const pick = async (name: string) => {
  await press([...host.querySelectorAll<HTMLElement>(".coll-tile")].find((b) => b.querySelector(".coll-tile-name")?.textContent === name)!);
  await vi.waitFor(() => expect(host.querySelectorAll(".board-stage .board-slot")).toHaveLength(2));
};
/** What moved for `tap`, by its place in the drawing. */
const movedBy = async (tap: () => Promise<void>) => {
  played = [];
  await tap();
  const all = [...host.querySelectorAll(".board-stage *")];
  return played.map((el) => all.indexOf(el));
};

it.each([
  ["Classic Felt", ["Lamp", "Deck"]], ["New Year Courtyard", ["Firecrackers", "Lanterns"]], ["Night Market", ["Lights", "Bubble tea"]],
  ["Koi Garden", ["Willow", "Koi"]], ["Winter Pines", ["Lights", "Snow globe"]],
])("%s has a chip for each thing that plays, owned or not, and one for no small prop", async (board, pieces) => {
  await pick(board);
  expect(names()).toEqual(pieces);
  expect(chips().map((c) => c.getAttribute("aria-label"))).toEqual(pieces.map((p) => `${p} animation`));
});

describe.each([["the Close-up", 0], ["the In game view", 1]] as const)("in %s", (_name, n) => {
  it.each([[0, "E"], [1, "R"]] as const)("chip %i plays what a tap on its widget plays, and waits as that does while it is playing", async (i, slot) => {
    await pick("Koi Garden");
    await view(n);
    const byChip = await movedBy(() => press(chips()[i]));
    expect(byChip.length).toBeGreaterThan(0);
    // the act has only begun: a second press is taken as a tap on a busy widget is
    expect(await movedBy(() => press(chips()[i]))).toEqual([]);
    await pick("Classic Felt");
    await pick("Koi Garden");
    await view(n);
    const byTap = await movedBy(() => press(host.querySelector<HTMLElement>(`.board-tap[data-taps="${slot}"]`)!));
    expect(byChip).toEqual(byTap);
  });
});

it("keeps the view you are in, and its names follow the language", async () => {
  await pick("Koi Garden");
  await view(0);
  await press(chips()[0]);
  expect(host.querySelector(".board-stage")?.getAttribute("data-view")).toBe("closeUp");
  await act(async () => { setLanguageChoice("zh-Hans"); });
  expect(names()).toEqual(["柳枝", "锦鲤"]);
  await act(async () => { setLanguageChoice("zh-Hant"); });
  expect(chips()[1].getAttribute("aria-label")).toBe("錦鯉動畫");
});
