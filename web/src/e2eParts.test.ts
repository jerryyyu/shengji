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

it("a known finding is excused alone, and never excuses a new one beside it", async () => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const rep = new Report("boards", { partial: true });
  await rep.check(PROPS, [prop(4, 19.1), prop(4, 20.9)]);
  await rep.check(PROPS, [prop(4, 19.2), prop(8, 0)]);
  await rep.check(PROPS, [prop(4, 12)]);
  // eight cards at a top prop are known at one distance, and at no other prop
  await rep.check(PROPS, [prop(4, 19.1), prop(8, 19.078125)]);
  await rep.check(PROPS, [prop(8, 18.9)]);
  await rep.check(PROPS, [prop(8, 19.078125).replace('"prop":0', '"prop":2')]);
  expect(rep.rows.map((r: { known?: string }) => !!r.known)).toEqual([true, false, false, true, false, false]);
});

it("your name tag beside New Year's blossom is known on an iPad mini in Linux's fonts, at one distance and nowhere else", async () => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const tag = { prop: 2, n: 1, name: "you-tagline", d: 14.488128860839863 };
  const known = async (platform: string, changes: object[], screen = "ipad-mini-land") => {
    const real = Object.getOwnPropertyDescriptor(process, "platform")!;
    Object.defineProperty(process, "platform", { ...real, value: platform });
    try {
      const rep = new Report("boards", { partial: true });
      await rep.check(PROPS.replace("phone-land-max", screen), changes.map((c) => JSON.stringify({ ...tag, ...c })));
      return !!rep.rows[0].known;
    } finally { Object.defineProperty(process, "platform", real); }
  };
  expect(await known("linux", [1, 2, 4, 8].map((n) => ({ n })))).toBe(true);
  for (const change of [{ d: 14.3 }, { d: 14.6 }, { prop: 3 }, { name: "win-tag" }]) expect(await known("linux", [{}, change])).toBe(false);
  expect(await known("linux", [{}], "ipad11-land")).toBe(false);
  expect(await known("darwin", [{}])).toBe(false);
});

it("every play too near a prop is reported, not only its nearest: a known one hides neither a later play nor a tag beside it", async () => {
  vi.spyOn(console, "log").mockImplementation(() => {});
  const cards = (d: number) => ({ prop: 0, name: "trick-cards", d });
  const seen: Record<number, { prop: number; name: string; d: number }[]> = { 1: [cards(40)], 4: [cards(19.2)], 8: [cards(20)] };
  const measured = async (plays: number[], beside: { prop: number; name: string; d: number }[] = []) => {
    const rep = new Report("boards", { partial: true });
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

it.each([["newyear", "moon"], ["moon", "newyear"]])("clearing %s's props names its own entries and leaves %s's known", (fixed, still) => {
  type Known = { suite: string; match: string };
  const known = (JSON.parse(fs.readFileSync(new URL("../e2e/known.json", import.meta.url), "utf8")) as Known[]).filter((k) => k.match.includes("window prop"));
  const parts = whole();
  parts.find((r) => r.suite === "boards")!.hits = known.map((k) => [k.match, k.match.includes(` ${still}:`) ? 1 : 0]);
  const found: string[] = gaps(parts, known, "linux");
  expect(found).toHaveLength(3);
  for (const line of found) expect(line).toContain(` ${fixed}: no play`);
});
