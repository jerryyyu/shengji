/// <reference types="node" />
// Under the chips on Collection > Tables: your own picture in the ring of the
// table on the stage, one picture a colour's size that chooses nothing.
import { act } from "react";
import { readFileSync } from "node:fs";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import type { ShopState } from "../store/shop";
import BoardsSection from "./BoardsSection";

vi.mock("../ws", () => ({ conn: { send: () => {}, reconnect: () => {} } }));

const KOI = "com.jerryyu.shengji.board.koi";
const user = (over: Partial<AuthUser> = {}): AuthUser => ({ name: "Ann", email: "a@x", picture: null, display_name: null, name_shown: "Ann",
  look: "fox/silver", board: "classic", products: [KOI], purchased_on: { [KOI]: "2020-11-27" }, features: { collection: true, boards: true }, ...over });
const shop: ShopState = { shown: false, prices: {}, settled: true, restore: false, inApp: false };
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const draw = () => act(async () => { root.render(<BoardsSection user={auth.state.user} shop={shop} onPick={() => {}} />); });
beforeEach(async () => {
  globalThis.fetch = vi.fn(async () => ({ status: 401, json: async () => ({}) }) as Response) as typeof fetch;
  auth.signedIn(user());
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await draw();
});
afterEach(() => { act(() => root.unmount()); host.remove(); auth.reset(); });

const press = (text: string) => act(async () => {
  [...host.querySelectorAll("button")].find((b) => (b.querySelector(".coll-tile-name") ?? b).textContent === text)!.click();
});
const ring = () => host.querySelector<SVGElement>(".coll-profile .ring")?.dataset["ring"];
const pictures = () => [...host.querySelectorAll(".coll-profile .portrait")];

it("wears the ring of the table on the stage, one coming soon too, and is not there for Classic Felt, which has none, its row kept", async () => {
  const row = () => host.querySelector(".board-pieces + .coll-profile + .coll-status")?.previousElementSibling?.childElementCount;
  expect(row()).toBe(0);
  for (const [name, id] of [["Koi Garden", "koi"], ["New Year Courtyard", "newyear"], ["Night Market", "market"], ["Winter Pines", "parlour"]] as const) {
    await press(name);
    await vi.waitFor(() => expect(ring()).toBe(id));
    expect(pictures()).toHaveLength(1);
  }
  await press("Classic Felt");
  expect(row()).toBe(0);
});

it("is there in both views, at a colour's size", async () => {
  await press("Koi Garden");
  for (const view of ["Close-up", "In game"]) {
    await press(view);
    await vi.waitFor(() => expect(ring()).toBe("koi"));
    expect(pictures()[0].getAttribute("width")).toBe("56");
  }
});

it("is your own as you wear it now, with no words, no tick and nothing to press", async () => {
  await press("Koi Garden");
  await vi.waitFor(() => expect(ring()).toBe("koi"));
  const fox = pictures()[0].outerHTML;
  await act(async () => { auth.updated(user({ look: "panda/classic" })); });
  await draw();
  expect(pictures()[0].outerHTML).not.toBe(fox);
  const row = host.querySelector(".coll-profile")!;
  expect([row.textContent, row.querySelector("button, [tabindex], [role], .coll-tick")]).toEqual(["", null]);
});

it("stands over one line that says when the table was bought, as a companion's does", async () => {
  await press("Koi Garden");
  expect(host.querySelector(".coll-status")?.textContent).toBe("Koi Garden · Purchased Nov 27, 2020");
  await press("Winter Pines");
  expect(host.querySelector(".coll-status")?.textContent).toBe("Winter Pines · Coming soon");
});

it("keeps its row's height with nothing in it, so nothing under it moves with the table", () => {
  const css = readFileSync("src/companion/collection.css", "utf8");
  expect(css).toMatch(/\.coll-profile \{[^}]*min-height: 60px;/);
  expect(css).toMatch(/\.coll-profile-picture \{[^}]*height: 60px;/);
  // moved as it is drawn alone: a margin or a height would move the button with it
  expect(css).toMatch(/\.coll-profile:empty \+ \.coll-status \{ translate: 0 -\d+px; \}/);
});
