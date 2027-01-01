// A part's own file not arriving in the middle of a game, or in the Collection.
import { Suspense, act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { auth } from "../auth";
import type { AuthUser } from "../auth";
import { CLASSIC } from "../boards/registry";
import type { GameState } from "../protocol";
import CollectionPage from "./CollectionPage";
import { TableBoard, XrayPanel } from "./tableParts";

const gone = vi.hoisted(() => () => { throw new Error("Failed to fetch dynamically imported module"); });
vi.mock("../boards/TableBoard", gone);
vi.mock("./XrayPanel", gone);
vi.mock("./BoardsSection", gone);
vi.mock("../ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => { host = document.body.appendChild(document.createElement("div")); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); });
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 30)); });

it("a table goes on without its board's art, or the debug overlay", async () => {
  const state = {} as GameState;
  await act(async () => {
    root.render(
      <main><Suspense fallback={null}><TableBoard board={CLASSIC} state={state} /></Suspense>
        <Suspense fallback={null}><XrayPanel state={state} onClose={() => {}} /></Suspense><p>the game</p></main>);
  });
  await settle();
  expect(host.innerHTML).toBe("<main><p>the game</p></main>");
});

it("the Collection stands without its Tables", async () => {
  const user: AuthUser = { name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", look: "bun/plain", products: [], board: "classic", features: { collection: true, boards: true } };
  vi.stubGlobal("fetch", async () => ({ status: 200, json: async () => user }));
  auth.signedIn(user);
  await act(async () => { root.render(<CollectionPage />); });
  await settle();
  await act(async () => { [...host.querySelectorAll<HTMLButtonElement>(".coll-tabs button")].find((b) => b.textContent === "Tables")?.click(); });
  await settle();
  expect([...host.querySelectorAll(".coll-tabs button")].map((b) => b.textContent)).toEqual(["Companions", "Tables"]);
});
