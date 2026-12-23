// Whose taps are heard: the server's word, and the last one given on the app's
// bundled page, which has no server.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { forEveryone, featuresOf } from "../../features";

const KEY = "shengji.boardSounds";
beforeEach(() => localStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); vi.doUnmock("../../auth"); });

async function heard(state: object, protocol = "https:"): Promise<boolean> {
  vi.resetModules();
  vi.stubGlobal("location", { protocol });
  vi.doMock("../../auth", () => ({ useAuth: () => state }));
  const { useBoardSounds } = await import("./access");
  const { soundHost } = await import("./host");
  const Probe = () => { useBoardSounds(); return null; };
  const root = createRoot(document.createElement("div"));
  await act(async () => { root.render(<Probe />); });
  act(() => root.unmount());
  return soundHost() !== null;
}
const signedIn = (sounds: boolean) => ({ status: "in", user: { features: { boards: true, ...(sounds ? { sounds } : {}) } } });

it("is on for an account it names or for everyone, and off without a word", async () => {
  expect(await heard(signedIn(true))).toBe(true);
  expect(await heard({ status: "out", user: null, sounds: true })).toBe(true);
  expect(await heard(signedIn(false))).toBe(false);
  expect(await heard({ status: "out", user: null })).toBe(false);
});

it("the bundled page follows the last word, which a failed read leaves alone", async () => {
  const offline = { status: "off", user: null };
  expect(await heard(offline, "capacitor:")).toBe(false);
  await heard(signedIn(true));
  for (const status of ["error", "loading"]) await heard({ status, user: null });
  expect(await heard(offline, "capacitor:")).toBe(true);
  await heard(signedIn(false));
  expect([await heard(offline, "capacitor:"), localStorage.getItem(KEY)]).toEqual([false, null]);
});

it("is read from what the server sends, and only from a plain yes", () => {
  expect(forEveryone({ sounds: true, boards: true, classic: "yes", other: true })).toEqual({ sounds: true, boards: true });
  expect(featuresOf({ sounds: true })).toEqual({ features: { sounds: true } });
});
