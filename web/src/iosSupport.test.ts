// @vitest-environment node
import { describe, expect, it } from "vitest";
import { deploymentTarget, judge, scanCss, scanJs } from "../scripts/check_ios_support.mjs";

const css = (text: string) => scanCss(text, 15).map((u) => u.name);
const js = (text: string) => scanJs(text, 15).map((u) => u.name);

describe("what the oldest iOS cannot read in the built page", () => {
  it("sees a range media query, a dvh and a container unit", () => {
    expect(css("@media (width>=700px){a{color:red}}")).toEqual(["css @media range"]);
    expect(css("@media (min-width:700px){a{color:red}}")).toEqual([]);
    expect(css("a{height:100dvh}")).toEqual(["css dvh"]);
    expect(css("a{width:50cqw}")).toEqual(["css cqw"]);
    expect(css("a:has(b){color:red}")).toEqual(["css :has()"]);
  });

  it("takes an older declaration before it, a prefix or an @supports as the way out", () => {
    expect(css("a{height:100%;height:100dvh}")).toEqual([]);
    expect(css("a{height:100dvh;height:100%}")).toEqual(["css dvh"]);
    expect(css("a{appearance:none}")).toEqual(["css appearance"]);
    expect(css("a{-webkit-appearance:none;appearance:none}")).toEqual([]);
    expect(css("@supports (height:1dvh){a{height:100dvh}}")).toEqual([]);
  });

  it("gives a custom property no such way out: its last value always stands", () => {
    expect(css("a{--h:100vh;--h:100dvh}")).toEqual(["css dvh"]);
  });

  it("sees the language's newer methods and syntax, not a page's own of another kind", () => {
    expect(js("Object.hasOwn(a, b)")).toEqual(["js Object.hasOwn()"]);
    expect(js("a.findLast(b); a.at(-1); a.find(b)")).toEqual(["js .findLast()", "js .at()"]);
    expect(js("/(?<=a)b/.test(c)")).toEqual(["js lookbehind"]);
    expect(js("d.showModal()")).toEqual(["js .showModal()"]);
    expect(js("({ at: 1 }).at; a.constructor(); toString()")).toEqual([]);
  });

  it("refuses what is not allowed, and an allowance nothing uses", () => {
    const uses = scanCss("a{text-wrap:balance}b{text-wrap:pretty}", 15);
    expect(judge(uses, { "css text-wrap": { why: "line breaks" } })).toEqual({ refused: [], unused: [] });
    expect(judge(uses, { "css text-wrap": { why: "line breaks", max: 1 } }).refused.map(([name]) => name)).toEqual(["css text-wrap"]);
    expect(judge(uses, { "css text-wrap": { why: "line breaks", in: ".html" } }).refused).not.toEqual([]);
    expect(judge(uses, {}).refused.map(([name]) => name)).toContain("css text-wrap");
    expect(judge([], { "css text-wrap": { why: "line breaks" } }).unused).toEqual(["css text-wrap"]);
  });

  it("reads the oldest iOS from the Xcode project, which must say one", () => {
    expect(deploymentTarget("IPHONEOS_DEPLOYMENT_TARGET = 15.0;\nIPHONEOS_DEPLOYMENT_TARGET = 15.0;")).toBe(15);
    expect(() => deploymentTarget("IPHONEOS_DEPLOYMENT_TARGET = 15.0;\nIPHONEOS_DEPLOYMENT_TARGET = 16.0;")).toThrow();
  });
});
