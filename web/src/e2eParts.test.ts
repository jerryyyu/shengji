// @vitest-environment node
/// <reference types="node" />
// The interaction suites' own bookkeeping: a known finding excuses itself and nothing beside it, and parts leave no gap.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, it, vi } from "vitest";

vi.stubEnv("OUT", fs.mkdtempSync(path.join(os.tmpdir(), "e2e-report-")));
// plain JavaScript outside src, so read by path
const at = (file: string): string => `../e2e/${file}.mjs`;
const { Report } = await import(/* @vite-ignore */ at("lib"));
const { SCRIPTED, gaps } = await import(/* @vite-ignore */ at("parts"));
const { clearances } = await import(/* @vite-ignore */ at("clearance"));
interface Part { suite: string; checks: number; failed: number; asked: string[]; ran: string[]; hits: [string, number][] }
const PROPS = "phone-land-max newyear: no play, tag or seat reaches a window prop";
const prop = (n: number, d: number) => JSON.stringify({ prop: 0, n, name: "trick-cards", d });
const whole = (): Part[] => SCRIPTED.map((suite: string) => ({ suite, checks: 1, failed: 0, asked: ["a", "b"], ran: ["a", "b"], hits: [["old", 1]] }));

function withKnownPlay() {
  const rep = new Report("boards", { partial: true });
  rep.known = [{ re: /"n":4,"name":"trick-cards","d":(19|20)\./, hits: 0, why: "fixture" }];
  return rep;
}

it.each(["newyear", "moon"])("%s: the four and eight card plays both have to clear the top props", async (board) => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const rep = new Report("boards", { partial: true });
  for (const n of [4, 8]) await rep.check(PROPS.replace("newyear", board), [prop(n, 19.078125)]);
  expect(rep.done()).toBe(1);
  expect(rep.rows.every((r: { known?: string }) => !r.known)).toBe(true);
});

it("a known finding is excused alone, and never excuses a new one beside it", async () => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const rep = withKnownPlay();
  await rep.check(PROPS, [prop(4, 19.1), prop(4, 20.9)]);
  await rep.check(PROPS, [prop(4, 19.2), prop(8, 0)]);
  await rep.check(PROPS, [prop(4, 12)]);
  expect(rep.rows.map((r: { known?: string }) => !!r.known)).toEqual([true, false, false]);
});

it.each(["newyear", "moon"])("%s: your name tag must clear the lower left prop on an iPad mini in Linux's fonts", async (board) => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const tag = { prop: 2, n: 1, name: "you-tagline", d: 14.488128860839863 };
  const real = Object.getOwnPropertyDescriptor(process, "platform")!;
  Object.defineProperty(process, "platform", { ...real, value: "linux" });
  try {
    const rep = new Report("boards", { partial: true });
    for (const n of [1, 2, 4, 8]) {
      await rep.check(PROPS.replace("newyear", board).replace("phone-land-max", "ipad-mini-land"), [JSON.stringify({ ...tag, n })]);
    }
    expect(rep.rows.every((r: { known?: string; ok: boolean }) => !r.ok && !r.known)).toBe(true);
  } finally { Object.defineProperty(process, "platform", real); }
});

it("every play too near a prop is reported, not only its nearest: a known one hides neither a later play nor a tag beside it", async () => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const cards = (d: number) => ({ prop: 0, name: "trick-cards", d });
  const seen: Record<number, { prop: number; name: string; d: number }[]> = { 1: [cards(40)], 4: [cards(19.2)], 8: [cards(20)] };
  const measured = async (plays: number[], beside: { prop: number; name: string; d: number }[] = []) => {
    const rep = withKnownPlay();
    const { least, close } = await clearances(plays.map((n) => ({ n })), async ({ n }: { n: number }) => [...seen[n], ...beside]);
    await rep.check(PROPS, close);
    return { least: least[0].d, reported: close.length, red: rep.done() };
  };
  expect(await measured([1, 4])).toEqual({ least: 19.2, reported: 1, red: 0 });
  expect(await measured([1, 4, 8])).toEqual({ least: 19.2, reported: 2, red: 1 });
  expect(await measured([4], [{ prop: 0, name: "lead-tag", d: 21 }])).toEqual({ least: 19.2, reported: 2, red: 1 });
});

it("parts that cover everything, with each known finding still there, leave no gap", () => {
  expect(gaps(whole(), [{ suite: "boards", match: "old", why: "w" }], "linux")).toEqual([]);
});

it("a missing suite, a section in no part, a failure and a finding that is gone each show", () => {
  const parts = whole().filter((r) => r.suite !== "gift");
  const boards = parts.find((r) => r.suite === "boards")!;
  boards.ran = ["a"]; boards.failed = 2; boards.hits = [["old", 0]];
  expect(gaps(parts, [{ suite: "boards", match: "old", why: "w" }, { suite: "boards", match: "mac", why: "w", platform: "darwin" }], "linux")).toEqual([
    'boards: "b" was in no part', "boards: 2 failed", "boards: known finding no longer fails, remove it from e2e/known.json: old (w)", "gift: no report"]);
});

it("a section taken by another part is no gap, and a finding seen by one part is not gone", () => {
  const parts = whole();
  parts.find((r) => r.suite === "boards")!.ran = ["a"];
  parts.push({ suite: "boards", checks: 1, failed: 0, asked: ["a", "b"], ran: ["b"], hits: [["old", 0]] });
  expect(gaps(parts, [{ suite: "boards", match: "old", why: "w" }], "linux")).toEqual([]);
});
