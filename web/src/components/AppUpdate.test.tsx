import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "../auth";
import { telemetry } from "../telemetry";
import { UpdateNeeded, UpdateRow, useUpdateRow } from "./AppUpdate";

let host: HTMLElement;
let root: Root;
const tap = vi.spyOn(telemetry, "tap");
const mount = (node: React.ReactNode) => act(async () => { root.render(node); });
const says = (app_update: object | undefined) => act(async () => { Object.assign(auth.state, { app_update }); });

function Row({ idle }: { idle: boolean }) {
  const row = useUpdateRow(idle);
  return row ? <UpdateRow to={row.to} onLater={row.later} /> : null;
}

beforeEach(async () => {
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  Object.assign(window, { Capacitor: { isNativePlatform: () => true } });
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue("(iPhone; CPU iPhone OS 15_6 like Mac OS X) ShengjiApp/1.0.2");
  tap.mockClear();
  await says({ to: "1.0.8", ios: "15.0" });
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  delete (window as { Capacitor?: unknown }).Capacitor;
  localStorage.clear();
  await says(undefined);
});

describe("the row on Play", () => {
  it("names the app's version and links to the App Store", async () => {
    await mount(<Row idle />);
    expect(host.querySelector(".update-row span")!.textContent).toBe("New app version 1.0.8");
    const link = host.querySelector<HTMLAnchorElement>("a.update-go")!;
    expect([link.textContent, link.getAttribute("href"), link.hasAttribute("target")])
      .toEqual(["Update", "https://apps.apple.com/app/id6833598710", false]);
  });

  it("shows at no other time, and not once put away", async () => {
    await mount(<Row idle={false} />);
    expect(host.innerHTML).toBe("");
    await mount(<Row idle />);
    await act(async () => { host.querySelector<HTMLButtonElement>("[aria-label='Not now']")!.click(); });
    expect(host.innerHTML).toBe("");
    expect(tap).toHaveBeenCalledWith("app_update_later");
    await mount(null);
    await mount(<Row idle />);
    expect(host.innerHTML).toBe("");
  });
});

describe("the card for an app that no longer works", () => {
  it("has Update alone, and Escape and the scrim leave it up", async () => {
    await says({ to: "1.0.8", ios: "15.0", least: "1.0.4" });
    await mount(<><Row idle /><UpdateNeeded calm /></>);
    expect(host.querySelector(".update-row")).toBeNull();
    const dialog = host.querySelector("dialog")!;
    expect(dialog.querySelector("h2")!.textContent).toBe("Update the app to keep playing");
    expect([...dialog.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Update"]);
    expect(document.activeElement).toBe(dialog.querySelector("button"));
    await act(async () => {
      dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      dialog.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(host.querySelector("dialog")).not.toBeNull();
  });

  it("waits for a table, a queue or a join to end, and is not for an app that works", async () => {
    await says({ to: "1.0.8", ios: "15.0", least: "1.0.4" });
    await mount(<UpdateNeeded calm={false} />);
    expect(host.querySelector("dialog")).toBeNull();
    await says({ to: "1.0.8", ios: "15.0" });
    await mount(<UpdateNeeded calm />);
    expect(host.querySelector("dialog")).toBeNull();
  });
});
