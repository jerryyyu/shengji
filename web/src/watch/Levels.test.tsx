import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { GameState } from "../protocol";
import Levels from "./Levels";

it("gives each team's level in its seats' colour, named for its players", () => {
  const players = ["Mei", "Li", "Alice", "Lin"].map((name, seat) => ({ name, seat }));
  const host = document.createElement("div");
  host.innerHTML = renderToStaticMarkup(<Levels state={{ players, levels: ["10", "Q"] } as unknown as GameState} />);
  expect([...host.querySelectorAll(".watch-level")].map(chip => [chip.getAttribute("title"), chip.querySelector(".level-value")?.textContent,
    !!chip.querySelector(".team-dot.t0")])).toEqual([["Mei & Alice: Level 10", "10", true], ["Li & Lin: Level Q", "Q", false]]);
});
