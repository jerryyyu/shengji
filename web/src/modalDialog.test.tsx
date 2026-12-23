import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ConfirmSheet from "./components/ConfirmSheet";
import HeardSheet from "./components/HeardSheet";
import ResultDialog from "./components/ResultDialog";
import GiftSheet from "./gift/GiftSheet";
import { closeModal, openModal } from "./modalDialog";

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
