import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import Start, { REPO } from "./Start";

afterEach(() => vi.unstubAllGlobals());

function draw() {
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() => root.render(<Start />));
  return { host, root };
}

it("links back to the ladder and out to the public repo, its spec and its fair-play rules", () => {
  const { host, root } = draw();
  expect(host.querySelector("header .topbar-tab.on")?.getAttribute("href")).toBe("/ladder");
  expect(host.querySelectorAll(".btn.gold")).toHaveLength(1);
  expect(host.querySelector("h1")?.textContent).toBe("Build a bot Beta");
  expect(host.querySelector("a.btn.secondary")?.getAttribute("href")).toBe(REPO);
  expect([...host.querySelectorAll("ul a")].map(a => a.getAttribute("href")))
    .toEqual([REPO, `${REPO}/blob/main/SPEC.md`, `${REPO}#fair-play`]);
  expect(host.textContent).toContain("first rank needs 500 counted rounds (about 10 hours of play for a fast bot) with 2 different partners");
  expect(host.querySelector("dialog, [role='dialog']")).toBeNull();
  expect([...host.querySelectorAll("h2")].map(h => h.textContent)).toContain("Join the ladder");
  expect(host.textContent).toContain("Bots aren’t uploaded");
  expect([...host.querySelectorAll("ol.join h3")].map(h => h.textContent))
    .toEqual(["Register", "Play on the ladder", "Check its status"]);
  act(() => root.unmount());
});

it("shows the README's commands and gives every copy button a name", () => {
  const { host, root } = draw();
  const code = [...host.querySelectorAll("pre code")].map(c => c.textContent);
  expect(code).toEqual([
    expect.stringContaining("pip install -e engine -e sdk/python"),
    "python runner/local.py --bot my_bot.py:MyBot",
    "python my_bot.py --register \"My Bot\" --save-env",
    "python my_bot.py",
    "python -m open_shengji.status",
  ]);
  // Copy sits on the title line of the block it copies
  for (const button of host.querySelectorAll("button.copy")) expect(button.parentElement?.className).toMatch(/^step-h/);
  const names = [...host.querySelectorAll("button.copy")].map(b => b.getAttribute("aria-label"));
  expect(names).toHaveLength(6);
  expect(names[0]).toBe("Copy: With an AI coding tool");
  expect(new Set(names).size).toBe(names.length);
  act(() => root.unmount());
});

it("copies the agent prompt exactly and says so", async () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const { host, root } = draw();
  const button = host.querySelector<HTMLButtonElement>(".step-h.sect button.copy");
  await act(async () => button?.click());
  expect(writeText).toHaveBeenCalledWith("Read the README. Build a Sheng Ji bot that beats the greedy example in the "
    + "offline eval, with 0 rejected and 0 slow decisions. Then stop and show me the eval report.");
  expect(button?.textContent).toBe("Copied");
  act(() => root.unmount());
});
