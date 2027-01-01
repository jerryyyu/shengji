import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ConfirmSheet from "./components/ConfirmSheet";
import ConnectionPill from "./components/ConnectionPill";
import HeardSheet from "./components/HeardSheet";
import OpponentActions from "./components/OpponentActions";
import ResultDialog from "./components/ResultDialog";
import { IdentitySheet } from "./components/GuestChip";
import GiftSheet from "./gift/GiftSheet";
import { guestName } from "./guestName";
import { closeModal, openModal } from "./modalDialog";
import { focusables } from "./tabStops";

/** iOS 15.0 to 15.3: a dialog is an element with no methods of its own. */
const METHODS = ["showModal", "close"] as const;
const own = METHODS.map((m) => Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, m));
let page: HTMLElement;
let outside: HTMLButtonElement;
let root: Root;

beforeEach(() => {
  for (const m of METHODS) Object.defineProperty(HTMLDialogElement.prototype, m, { configurable: true, value: undefined });
  outside = document.body.appendChild(document.createElement("button"));
  page = document.body.appendChild(document.createElement("div"));
  root = createRoot(page);
  outside.focus();
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  page.remove();
  outside.remove();
  METHODS.forEach((m, i) => {
    if (own[i]) Object.defineProperty(HTMLDialogElement.prototype, m, own[i]);
    else delete (HTMLDialogElement.prototype as Partial<HTMLDialogElement>)[m];
  });
});

const show = (node: React.ReactNode) => act(async () => { root.render(node); });
const dialog = () => page.querySelector("dialog")!;
const press = async (key: string, shiftKey = false) => {
  const e = new KeyboardEvent("keydown", { key, shiftKey, bubbles: true, cancelable: true });
  await act(async () => { document.activeElement!.dispatchEvent(e); });
  return e.defaultPrevented;
};
const result = (onDismiss?: () => void) => (
  <ResultDialog titleId="t" onDismiss={onDismiss}>
    <h2 id="t" tabIndex={-1}>You win</h2><button>Leave</button><button>Next</button>
  </ResultDialog>
);

describe("a round's result where there is no showModal", () => {
  it("is a modal dialog, with the page behind it held still until it closes", async () => {
    await show(result());
    expect([dialog().hasAttribute("open"), dialog().getAttribute("role"), dialog().getAttribute("aria-modal"), dialog().dataset.modal])
      .toEqual([true, "dialog", "true", undefined]);
    expect([outside.hasAttribute("inert"), outside.getAttribute("aria-hidden")]).toEqual([true, "true"]);
    await show(null);
    expect([outside.hasAttribute("inert"), outside.hasAttribute("aria-hidden")]).toEqual([false, false]);
    expect(document.activeElement).toBe(outside);
  });

  it("keeps Tab inside, both ways, from its heading too", async () => {
    await show(result());
    const [leave, next] = dialog().querySelectorAll("button");
    expect(document.activeElement).toBe(dialog().querySelector("h2"));
    expect(await press("Tab", true)).toBe(true);
    expect(document.activeElement).toBe(next);
    expect(await press("Tab")).toBe(true);
    expect(document.activeElement).toBe(leave);
    expect(await press("Tab")).toBe(false);   // the browser's own step to the next button
    expect(await press("Tab", true)).toBe(true);
    expect(document.activeElement).toBe(next);
  });

  it("closes on Escape for a watcher, once, and stays for a player", async () => {
    const dismissed = vi.fn();
    await show(result(dismissed));
    expect(await press("Escape")).toBe(true);
    expect(dismissed).toHaveBeenCalledOnce();
    await show(null);
    await show(result());
    expect(await press("Escape")).toBe(true);
    expect(dialog().hasAttribute("open")).toBe(true);
  });
});

describe("the other dialogs where there is no showModal", () => {
  it.each([
    ["the confirm sheet", (done: () => void) => <ConfirmSheet title="Leave?" cancel="Stay" confirm="Leave" onConfirm={() => {}} onCancel={done} />],
    ["the gift", (done: () => void) => <GiftSheet name="Mei" onClose={done} />],
  ])("%s answers Escape once, keeps Tab, and holds the page", async (_, sheet) => {
    const done = vi.fn();
    await show(sheet(done));
    expect(outside.getAttribute("aria-hidden")).toBe("true");
    const stops = [...dialog().querySelectorAll("button")];
    stops.at(-1)!.focus();
    await press("Tab");
    expect(document.activeElement).toBe(stops[0]);
    await press("Escape");
    expect(done).toHaveBeenCalledOnce();
    await show(null);
    expect(outside.hasAttribute("inert")).toBe(false);
  });

  it("the install-source ask holds the page and gives it back", async () => {
    await show(<HeardSheet />);
    expect(outside.hasAttribute("inert")).toBe(true);
    await show(null);
    expect(outside.hasAttribute("inert")).toBe(false);
  });
});

describe("a layer over a dialog where there is no showModal", () => {
  /** Tab from the last stop of `top`, and Shift+Tab from its first, stay in it. */
  const cycles = async (top: Element) => {
    const stops = focusables(top as HTMLElement);
    expect(stops.length).toBeGreaterThan(1);
    stops.at(-1)!.focus();
    await press("Tab");
    expect(document.activeElement).toBe(stops[0]);
    await press("Tab", true);
    expect(document.activeElement).toBe(stops.at(-1));
  };

  it.each([
    ["the result", (under: () => void, over: React.ReactNode) => (
      <ResultDialog titleId="t" onDismiss={under}><h2 id="t" tabIndex={-1}>You win</h2><button>Details</button><button>Next</button>{over}</ResultDialog>)],
    ["a player's result", (_: () => void, over: React.ReactNode) => (
      <ResultDialog titleId="t"><h2 id="t" tabIndex={-1}>You win</h2><button>Details</button><button>Next</button>{over}</ResultDialog>)],
  ])("Leave over %s: one step a Tab, and Escape closes Leave alone", async (_, within) => {
    const under = vi.fn(), stay = vi.fn();
    await show(within(under, <ConfirmSheet title="Leave?" cancel="Stay" confirm="Leave" onConfirm={() => {}} onCancel={stay} />));
    await cycles(page.querySelector("[role='alertdialog']")!);
    await press("Escape");
    expect([stay.mock.calls.length, under.mock.calls.length]).toEqual([1, 0]);
    // Leave put away: the keys are the result's again
    await show(within(under, null));
    await cycles(dialog());
  });

  it.each([
    ["the result", (under: () => void) => result(under)],
    ["the gift", (under: () => void) => <GiftSheet name="Mei" onClose={under} />],
  ])("the name and sign-in sheet over %s: its own Tab and Escape", async (_, below) => {
    const under = vi.fn();
    await show(<>{below(under)}<IdentitySheet /></>);
    await act(async () => { guestName.open("round_end"); });
    const sheet = dialog().querySelector(".identity-sheet")!;
    expect(sheet).not.toBeNull();
    await cycles(sheet);
    await press("Escape");
    expect(dialog().querySelector(".identity-sheet")).toBeNull();
    expect(under).not.toHaveBeenCalled();
    dialog().querySelector("button")!.focus();
    await press("Escape");
    expect(under).toHaveBeenCalledOnce();
  });

  it("a result over the open player menu: the menu is held, and gets no key", async () => {
    const closed = vi.fn();
    const menu = <OpponentActions room="WXYZ" seat={1} name="Mei" onClose={closed} />;
    await show(<>{menu}{null}</>);
    expect(page.hasAttribute("inert")).toBe(true);        // the menu holds the page the result opens in
    await show(<>{menu}{result()}</>);
    expect(document.querySelector(".opp-actions-scrim")!.hasAttribute("inert")).toBe(true);
    await cycles(dialog());
    await press("Escape");
    expect(closed).not.toHaveBeenCalled();
  });

  it("No connection over a result: its Retry keeps the keys, and the result gets them back", async () => {
    const under = vi.fn();
    const lost = <ConnectionPill status="open" inRoom inGame={false} ended={{ title: "The table ended", onLeave: () => {} }} />;
    await show(result(under));
    await show(<>{result(under)}{lost}</>);
    expect(document.activeElement!.closest(".conn-lost")).not.toBeNull();
    await press("Tab");
    await press("Escape");
    expect(document.activeElement!.closest(".conn-lost")).not.toBeNull();
    expect(under).not.toHaveBeenCalled();
    await show(result(under));
    expect(dialog().closest("[inert]")).toBeNull();
  });
});

it("with showModal, the dialog is the browser's: nothing is added but the mark the CSS reads", () => {
  const d = page.appendChild(document.createElement("dialog"));
  const showModal = vi.fn(), close = vi.fn();
  Object.defineProperties(d, { showModal: { value: showModal }, close: { value: close } });
  openModal(d, true);
  expect(showModal).toHaveBeenCalledOnce();
  expect([d.dataset.modal, d.getAttribute("role"), outside.hasAttribute("inert")]).toEqual(["", null, false]);
  const cancelled = vi.fn();
  d.addEventListener("cancel", cancelled);
  d.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  expect(cancelled).not.toHaveBeenCalled();
  closeModal(d);
  expect(close).toHaveBeenCalledOnce();
});
