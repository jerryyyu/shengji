// The rings' own file not arriving (a dropped connection, a page older than
// the server's files) in the middle of a game.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { SeatPortrait } from "./SeatPortrait";
import { ProfileCircle } from "../components/ProfileCircle";

vi.mock("./Rings", () => { throw new Error("Failed to fetch dynamically imported module"); });

it("leaves the picture as it is and the table standing", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const show = (ring?: string) => act(async () => {
    root.render(<main><SeatPortrait className="opp-portrait" look="bun/plain" ring={ring} size={20} /><p>the game</p></main>);
  });
  await show();
  await show("koi");
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect([host.querySelectorAll(".portrait").length, host.querySelector(".ring"), host.querySelector("p")?.textContent]).toEqual([1, null, "the game"]);
  act(() => root.unmount());
  host.remove();
});

it("leaves the Collection's picture plain, in its own row", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () => { root.render(<ProfileCircle look="bun/plain" ring="koi" />); });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect([host.querySelectorAll(".coll-profile .portrait").length, host.querySelector(".ring")]).toEqual([1, null]);
  act(() => root.unmount());
  host.remove();
});
