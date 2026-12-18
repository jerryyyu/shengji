import { act } from "react";

/** Deliver a touch now and let the test defer its uncancelled click until
 *  playback advances, as WebKit can do on a changing table. */
export async function tap(el: HTMLElement) {
  const touch = { identifier: 1, clientX: 10, clientY: 10, target: el };
  const fire = (type: string, touches: unknown[]) => {
    const event = new Event(type, { bubbles: true, cancelable: true });
    Object.assign(event, { touches, changedTouches: [touch], targetTouches: touches });
    return el.dispatchEvent(event);
  };
  let click = false;
  await act(async () => {
    fire("touchstart", [touch]);
    click = fire("touchend", []);
  });
  return async () => {
    if (click) await act(async () => { el.click(); });
  };
}
