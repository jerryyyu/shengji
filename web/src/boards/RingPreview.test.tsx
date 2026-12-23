// The Collection's preview of the ring a board comes with: on your own
// picture, for the board on the stage, in the Table view alone.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import BoardsSection from "../components/BoardsSection";
import type { ShopState } from "../store/shop";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

const user = (over: Partial<AuthUser> = {}): AuthUser => ({ name: "Ann", email: "a@x", picture: null, display_name: null, name_shown: "Ann",
  look: "fox/silver", board: "classic", products: [], features: { collection: true, boards: true }, ...over });
const shop: ShopState = { shown: false, prices: {}, settled: true, restore: false, inApp: false };
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  globalThis.fetch = vi.fn(async () => ({ status: 401, json: async () => ({}) }) as Response) as typeof fetch;
  auth.signedIn(user());
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); auth.reset(); });

const draw = () => act(async () => { root.render(<BoardsSection user={auth.state.user} shop={shop} onPick={() => {}} />); });
const press = (text: string) => act(async () => {
  [...host.querySelectorAll("button")].find((b) => (b.querySelector(".coll-tile-name") ?? b).textContent === text)!.click();
});
const ring = () => host.querySelector<SVGElement>(".ring-preview > .ring")?.dataset["ring"];
const picture = () => host.querySelector(".ring-preview > .portrait")?.outerHTML;

it("is the ring of the board on the stage, one coming soon too, and nothing at all for Classic Felt", async () => {
  await draw();
  expect(host.querySelector(".ring-preview")).toBeNull();
  for (const [name, id] of [["Koi Garden", "koi"], ["New Year Courtyard", "newyear"], ["Night Market", "market"], ["Winter Pines", "parlour"]] as const) {
    await press(name);
    await vi.waitFor(() => expect(ring()).toBe(id));
  }
  await press("Classic Felt");
  expect(host.querySelector(".ring-preview")).toBeNull();
});

it("is in the Table view alone", async () => {
  await draw();
  await press("Koi Garden");
  await vi.waitFor(() => expect(ring()).toBe("koi"));
  await press("Close-up");
  expect(host.querySelector(".ring-preview")).toBeNull();
  await press("Table");
  expect(ring()).toBe("koi");
});

it("is round your own picture as you wear it now, and adds no words and nothing to press", async () => {
  await draw();
  await press("Koi Garden");
  await vi.waitFor(() => expect(ring()).toBe("koi"));
  const fox = picture();
  await act(async () => { auth.updated(user({ look: "panda/classic" })); });
  expect(picture()).not.toBe(fox);
  const box = host.querySelector(".ring-preview")!;
  expect([box.textContent, box.getAttribute("aria-hidden"), box.querySelector("button, [tabindex]")]).toEqual(["", "true", null]);
});
