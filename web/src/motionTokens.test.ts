// @vitest-environment node
/// <reference types="node" />
// Keeps the CSS motion custom properties in tokens.css and the TS tokens in
// src/motion.ts in step: every DUR entry is a --dur-* of the same ms, every
// EASE entry an --ease-* of the same curve, and no motion token is missing
// from the other side.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { cssTokens } from "./cssTokens";
import { DUR, EASE } from "./motion";

const tokens = cssTokens(readFileSync(new URL("./tokens.css", import.meta.url), "utf8"));
const kebab = (k: string) => k.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);

describe("tokens", () => {
  it("match the CSS custom properties", () => {
    for (const [k, v] of Object.entries(DUR)) expect(tokens[`--dur-${k}`], k).toBe(`${v}ms`);
    for (const [k, v] of Object.entries(EASE)) expect(tokens[`--ease-${kebab(k)}`], k).toBe(v);
  });

  it("cover the new entries: instant, stagger, enter and sheet; out and in", () => {
    expect([DUR.stagger, DUR.instant, DUR.enter, DUR.sheet]).toEqual([60, 80, 200, 320]);
    expect(EASE.out).toBe("cubic-bezier(0.23, 1, 0.32, 1)");
    expect(EASE.in).toBe("cubic-bezier(0.32, 0, 0.67, 0)");
  });

  it("every --ease-* has its EASE entry; every --dur-* below a second its DUR entry or a named reason", () => {
    // fade and capsule are folded into enter and reflow by a later change;
    // scripted is How to play's story beat, set in CSS alone
    const CSS_ONLY = new Set(["fade", "capsule", "scripted"]);
    const ease = Object.keys(tokens).filter((n) => n.startsWith("--ease-")).map((n) => n.slice(7));
    expect(ease.sort()).toEqual(Object.keys(EASE).map(kebab).sort());
    for (const n of Object.keys(tokens).filter((x) => x.startsWith("--dur-"))) {
      const k = n.slice(6);
      if (!CSS_ONLY.has(k)) expect(Object.keys(DUR), n).toContain(k);
    }
  });
});
