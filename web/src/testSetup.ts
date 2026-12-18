// Shared by every test file (vitest.config.ts setupFiles).
//
// Tests that call vi.resetModules() re-import the app for each test. A dynamic
// import still loading when the registry is reset (the idle prefetch of the
// offline server or of an on-demand page, a lazy component) goes on loading
// modules after the reset: a module it was part-way through evaluating is
// then evaluated a second time, and the next test's app can hold two copies
// of one store (the chip reading one guest name, the Join panel another).
// Every import a test started settles before the next test begins.
import { afterEach, beforeEach, vi } from "vitest";

afterEach(async () => {
  await vi.dynamicImportSettled();
});

beforeEach(async () => {
  await vi.dynamicImportSettled();
  // A guest wears the look its device key draws (`companion/own.ts`): one fixed
  // key, which draws the Tractor in red, keeps a guest's screens the same in
  // every test that does not set its own.
  try { window.localStorage.setItem("shengji.device", "abcdefghijklmnopqrstuv"); } catch { /* no DOM */ }
  // The one install-source ask (heardFrom.ts) shows once on a new device's
  // first return to the Play tab; every test's device has been asked, and
  // the ask's own tests clear this.
  try { window.localStorage.setItem("shengji.heard", "1"); } catch { /* no DOM */ }
});
