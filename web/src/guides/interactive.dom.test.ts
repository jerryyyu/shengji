// @vitest-environment jsdom
// The replay of a long list of examples, in a DOM.
import { expect, it, vi } from "vitest";
import { EXAMPLE_JS } from "./interactive";

it("replays a short capture in order, cancels the previous play and respects reduced motion", () => {
  const motion = new EventTarget();
  let reduced = false;
  Object.defineProperty(motion, "matches", { get: () => reduced });
  const cancel = vi.fn();
  const animate = vi.fn(() => ({ cancel }));
  const original = Object.getOwnPropertyDescriptor(Element.prototype, "animate");
  Object.defineProperty(Element.prototype, "animate", { configurable: true, value: animate });
  try {
    vi.stubGlobal("matchMedia", () => motion);
    vi.stubGlobal("IntersectionObserver", undefined);
    document.body.innerHTML = '<figure><svg class="gv-trick" aria-labelledby="gv1"><title id="gv1">Capture</title>'
      + '<g class="gv-p"></g><g class="gv-p"><g class="gv-win"></g></g></svg></figure>';
    new Function(EXAMPLE_JS)();
    const button = document.querySelector("button");
    expect(animate).not.toHaveBeenCalled();
    button?.click();
    expect(animate.mock.calls).toMatchObject([
      [expect.any(Array), { delay: 0 }], [expect.any(Array), { delay: 600 }], [expect.any(Array), { delay: 1200 }],
    ]);
    button?.click();
    expect(cancel).toHaveBeenCalledTimes(3);
    reduced = true;
    motion.dispatchEvent(new Event("change"));
    expect(cancel).toHaveBeenCalledTimes(6);
    button?.click();
    expect(animate).toHaveBeenCalledTimes(6);
  } finally {
    vi.unstubAllGlobals();
    if (original) Object.defineProperty(Element.prototype, "animate", original);
    else Reflect.deleteProperty(Element.prototype, "animate");
  }
});
