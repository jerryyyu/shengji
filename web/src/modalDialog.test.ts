import { describe, expect, it, vi } from "vitest";
import { closeModal, openModal } from "./modalDialog";

/** A dialog as iOS 15.0 to 15.3 has it: an element with no methods of its own. */
const plain = () => Object.assign(document.createElement("dialog"), { showModal: undefined, close: undefined }) as unknown as HTMLDialogElement;

describe("a modal dialog", () => {
  it("opens and closes where the WebView has no showModal", () => {
    const d = plain();
    openModal(d);
    expect(d.hasAttribute("open")).toBe(true);
    expect(d.dataset.modal).toBeUndefined();
    closeModal(d);
    expect(d.hasAttribute("open")).toBe(false);
  });

  it("goes to the top layer where there is one, and says so to the CSS", () => {
    const d = Object.assign(document.createElement("dialog"), { showModal: vi.fn(), close: vi.fn() });
    openModal(d);
    expect(d.showModal).toHaveBeenCalledOnce();
    expect(d.dataset.modal).toBe("");
    closeModal(d);
    expect(d.close).toHaveBeenCalledOnce();
  });
});
