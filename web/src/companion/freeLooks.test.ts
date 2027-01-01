import { describe, expect, it } from "vitest";
import { DRAWINGS } from "./kinds";
import { COMPANIONS, COMPANION_KINDS, FREE_KINDS, lookCatalogue, parseLook } from "./look";
import { parseArt } from "./Tractor";

describe("the free companions", () => {
  it("are the Tractor, the Bun, the Chick and the Sparrow, four colours each beside the Tractor's eight", () => {
    expect(FREE_KINDS).toEqual(["tractor", "bun", "chick", "sparrow"]);
    expect(COMPANION_KINDS).toEqual(["tractor", "bun", "chick", "sparrow", "lamb", "panda", "cat", "lion", "rabbit", "fox", "dragon"]);
    expect(COMPANIONS.bun).toEqual(["plain", "custard", "taro", "peach"]);
    expect(COMPANIONS.chick).toEqual(["yellow", "cream", "cocoa", "ink"]);
    expect(COMPANIONS.sparrow).toEqual(["tree", "java", "snow", "oriole"]);
    expect(parseLook("chick/ink")).toEqual({ kind: "chick", colour: "ink" });
    // a colour of another companion, or one not drawn here, is the default
    for (const bad of ["bun/red", "sparrow/plain", "goat/newyear", "chick/ink/x"]) {
      expect(parseLook(bad)).toEqual({ kind: "tractor", colour: "red" });
    }
    const fresh = lookCatalogue({ rounds: 0, ranked_wins: 0 }, "tractor/red");
    for (const kind of ["bun", "chick", "sparrow"]) {
      const mine = fresh.filter((e) => e.id.startsWith(`${kind}/`));
      expect(mine).toHaveLength(4);
      expect(mine.every((e) => e.unlocked && e.needs === null)).toBe(true);
    }
  });

  it("every look draws every pose as elements with one body, and each portrait is its own", () => {
    const urls = new Set<string>();
    for (const kind of FREE_KINDS) {
      for (const colour of COMPANIONS[kind]) {
        for (const pose of ["idle", "hop", "cheer", "sleep", "react"] as const) {
          const nodes = parseArt(DRAWINGS[kind].markup(colour, "t", { pose }));
          expect(nodes.filter((n) => n[1].class === "cmp-body")).toHaveLength(1);
          // the cheer's confetti stands outside the body, so the figure jumps through it
          expect(nodes.some((n) => n[1].class === "cmp-confetti")).toBe(pose === "cheer");
        }
        urls.add(DRAWINGS[kind].portraitUrl(colour, true));
        expect(DRAWINGS[kind].colourName(colour).zh).not.toBe("");
      }
    }
    expect(urls.size).toBe(FREE_KINDS.reduce((n, k) => n + COMPANIONS[k].length, 0));
  });

  it("the Tractor carries its rider, in its portrait too", () => {
    const tractor = DRAWINGS.tractor.markup("red", "t", { pose: "idle" });
    expect(tractor).toContain('class="cmp-rider"');
    expect(decodeURIComponent(DRAWINGS.tractor.portraitUrl("red", false))).toContain("cmp-rider");
  });

  it("stands on its ground shadow with no team pad, and no figure is painted in a team's colour", () => {
    for (const kind of FREE_KINDS) {
      const svg = DRAWINGS[kind].markup(COMPANIONS[kind][0], "t", {});
      expect(svg).not.toContain("cmp-pad");
      expect(svg).toContain('class="cmp-shadow"');
      expect(svg).not.toMatch(/cmp-team|#5b9dff|#ff9d4d/);
    }
  });
});
