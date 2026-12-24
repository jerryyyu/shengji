// Every store colour draws the full pose set and its signature reaction.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Stage } from "../components/CharacterPage";
import { Companion, pickSuit } from "./Companion";
import { DRAWINGS } from "./kinds";
import type { DrawnKind } from "./kinds";
import { SOLD_COLOURS, SOLD_PRODUCTS } from "./characters";
import { COMPANIONS, isKind, parseLook } from "./look";
import { parseArt } from "./Tractor";
import { readFileSync } from "node:fs";

const STORE: Record<string, readonly string[]> = Object.fromEntries(
  Object.entries(SOLD_COLOURS).map(([kind, colours]) => [kind, Object.keys(colours)]),
);
const KINDS = Object.keys(STORE) as DrawnKind[];
type Node = ReturnType<typeof parseArt>[number];
const flat = (nodes: Node[]): Node[] => nodes.flatMap((n) => [n, ...flat(n[2])]);
/** A sheet with its comments taken out. */
const sheet = (name: string) => readFileSync(`${import.meta.dirname}/${name}`, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const storeCss = sheet("companion.store.css");
const baseCss = sheet("companion.css");
const classes = (markup: string) => new Set(flat(parseArt(markup)).flatMap((n) => String(n[1].class ?? "").split(" ")));

describe("the store characters' drawings", () => {
  it("every colour draws every pose with one body, and each portrait is its own", () => {
    const urls = new Set<string>();
    for (const kind of KINDS) {
      expect(STORE[kind]).toHaveLength(4);
      for (const colour of STORE[kind]) {
        for (const pose of ["idle", "hop", "cheer", "sleep", "react"] as const) {
          const nodes = parseArt(DRAWINGS[kind].markup(colour as never, "t", { pose }));
          expect(nodes.filter((n) => n[1].class === "cmp-body")).toHaveLength(1);
          expect(nodes.some((n) => n[1].class === "cmp-confetti")).toBe(pose === "cheer");
        }
        urls.add(DRAWINGS[kind].portraitUrl(colour as never, true));
        expect(DRAWINGS[kind].colourName(colour as never).hant).not.toBe("");
      }
      expect(DRAWINGS[kind].char).toBe(true);
    }
    expect(urls.size).toBe(KINDS.length * 4);
  });

  it("each signature carries its own moment, drawn only for the reaction", () => {
    const moment: Record<string, string[]> = {
      lamb: ["cmp-petals", "cmp-petals2", "cmp-impact", "cmp-dizzy"],
      panda: ["cmp-crumbs"],
      rabbit: ["cmp-half-l", "cmp-half-r", "cmp-reach", "cmp-crumbs"],
      cat: ["cmp-card", "cmp-suit-s", "cmp-suit-h", "cmp-suit-c", "cmp-suit-d", "cmp-suit-j"],
      fox: ["cmp-wisp"],
      lion: ["cmp-costume", "cmp-pop"],
      dragon: ["cmp-flare"],
    };
    for (const kind of KINDS) {
      const colour = STORE[kind][0] as never;
      const react = classes(DRAWINGS[kind].markup(colour, "t", { pose: "react" }));
      const idle = classes(DRAWINGS[kind].markup(colour, "t", { pose: "idle" }));
      for (const c of moment[kind]) {
        expect([kind, c, react.has(c)]).toEqual([kind, c, true]);
        expect([kind, c, idle.has(c)]).toEqual([kind, c, false]);
      }
    }
  });

  it("stands on its ground shadow with no team pad, and no figure is painted in a team's colour", () => {
    for (const kind of KINDS) {
      const svg = DRAWINGS[kind].markup(STORE[kind][0] as never, "t", {});
      expect(svg).not.toContain("cmp-pad");
      expect(svg).toContain('class="cmp-shadow"');
      expect(svg).not.toMatch(/cmp-team|#5b9dff|#ff9d4d/);
    }
  });

  it("each product has four wearable colours", () => {
    expect(COMPANIONS.lamb).toEqual(["newyear", "jade", "ink", "lacquer"]);
    expect(COMPANIONS.panda).toEqual(["classic", "russet", "ink", "gilded"]);
    expect(COMPANIONS.cat).toEqual(["white", "black", "gold", "calico"]);
    expect(COMPANIONS.lion).toEqual(["red", "yellow", "black", "green"]);
    expect(COMPANIONS.rabbit).toEqual(["moon", "osmanthus", "jade", "lotus"]);
    expect(COMPANIONS.fox).toEqual(["orange", "snow", "silver", "black"]);
    expect(COMPANIONS.dragon).toEqual(["red", "jade", "indigo", "lacquer"]);
    for (const [kind, colours] of Object.entries(STORE)) {
      expect(isKind(kind)).toBe(true);
      expect(SOLD_PRODUCTS).toHaveProperty(kind, `com.jerryyu.shengji.companion.${kind}`);
      for (const colour of colours) expect(parseLook(`${kind}/${colour}`)).toEqual({ kind, colour });
    }
  });

  it("every animation shorthand names its keyframes, which the minifier would otherwise drop", () => {
    const defined = new Set([...(baseCss + storeCss).matchAll(/@keyframes ([\w-]+)/g)].map((m) => m[1]));
    for (const [, value] of storeCss.matchAll(/animation:\s*([^;]+);/g)) {
      if (value.trim().startsWith("none")) continue;
      const names = value.split(/[\s,]+/).filter((w) => defined.has(w));
      expect([value, names.length]).toEqual([value, 1]);
    }
  });

  it("the Lucky Cat's card is a joker about one play in twelve, else one of the four suits", () => {
    const seen: Record<string, number> = {};
    for (let i = 0; i < 1200; i++) { const s = pickSuit((i + 0.5) / 1200); seen[s] = (seen[s] ?? 0) + 1; }
    expect(seen).toEqual({ j: 100, s: 275, h: 275, c: 275, d: 275 });
  });
});

describe("the figure", () => {
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => { host = document.createElement("div"); document.body.appendChild(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); });

  it("reuses its pose drawings per figure and refreshes them for motion and colour changes", () => {
    const markup = vi.spyOn(DRAWINGS.panda, "markup");
    const show = (state: "idle" | "react", still: boolean, colour: "gilded" | "classic" = "gilded") =>
      act(() => root.render(<Companion kind="panda" colour={colour} size={40} state={state} still={still} />));
    try {
      show("idle", true);
      const idle = host.innerHTML;
      show("react", false);
      const reaction = host.innerHTML;
      show("idle", true);
      expect(host.innerHTML).toBe(idle);
      show("react", false);
      expect(host.innerHTML).toBe(reaction);
      expect(markup).toHaveBeenCalledTimes(2);
      show("react", true);
      show("idle", true);
      expect(markup).toHaveBeenCalledTimes(3);
      show("idle", true, "classic");
      expect(host.innerHTML).not.toBe(idle);
      expect(markup).toHaveBeenCalledTimes(4);
    } finally {
      markup.mockRestore();
    }
  });

  it("sets the Lucky Cat's suit on each play of its reaction, and on nothing else", () => {
    act(() => root.render(<Companion kind="cat" colour={"white" as never} size={120} state="idle" />));
    expect(host.querySelector("svg")!.hasAttribute("data-suit")).toBe(false);
    act(() => root.render(<Companion kind="cat" colour={"white" as never} size={120} state="react" />));
    expect(host.querySelector("svg")!.getAttribute("data-suit")).toMatch(/^[shcdj]$/);
    act(() => root.render(<Companion kind="lamb" colour="newyear" size={120} state="react" />));
    expect(host.querySelector("svg")!.hasAttribute("data-suit")).toBe(false);
  });

  it("a character page holds the signature reaction for its whole length", () => {
    vi.useFakeTimers();
    try {
      act(() => root.render(<Stage kind="lion" colour={"red" as never} size={176} label="Dancing Lion" />));
      const pose = () => [...host.querySelector("svg")!.classList].find((c) => /^cmp-(idle|hop|cheer|react|sleep)$/.test(c));
      // idle, hop (its own length and a beat), idle, cheer, idle: then the reaction
      for (const ms of [3000, 750, 1200, 1450, 1200]) act(() => { vi.advanceTimersByTime(ms); });
      expect(pose()).toBe("cmp-react");
      act(() => { vi.advanceTimersByTime(DRAWINGS.lion.reactMs); });
      expect(pose()).toBe("cmp-react");
      act(() => { vi.advanceTimersByTime(300); });
      expect(pose()).toBe("cmp-sleep");
    } finally {
      vi.useRealTimers();
    }
  });

  it("a figure drawn still with the table's props moves no part of its drawing, for every kind, colour and pose", () => {
    // the sheets' one guarantee: a still figure's descendants animate nothing,
    // and no other rule can outrank it
    const css = baseCss + storeCss;
    expect(storeCss).toMatch(/\.cmp-fox\.cmp-still \.cmp-wisp,\s*\.cmp-dragon\.cmp-still \.cmp-cloud \{ opacity: 1; \}/);
    expect(css).toMatch(/\.cmp-still:not\(\.cmp-grow\),\s*\.cmp-still \* \{ animation: none !important; \}/);
    for (const [, value] of css.matchAll(/animation[\w-]*:\s*([^;]+);/g)) {
      if (value.includes("!important")) expect(value.trim()).toBe("none !important");
    }
    // the only animation a still figure's own svg may take is the level-up pop
    const animates = (body: string) => [...body.matchAll(/\banimation(?:-name)?:\s*([^;]+);/g)].some((d) => !d[1].trim().startsWith("none"));
    const svgLevel = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => animates(m[2]))
      .flatMap((m) => m[1].split(",")).map((sel) => sel.trim())
      .filter((sel) => sel && !sel.startsWith("@") && !sel.includes(" ") && !/^[\d.]+%|^from$|^to$/.test(sel));
    expect(svgLevel).toEqual([".cmp-grow"]);
    const colours: Record<string, readonly string[]> = COMPANIONS;
    for (const kind of Object.keys(DRAWINGS) as DrawnKind[]) {
      for (const colour of colours[kind]) {
        for (const state of ["idle", "hop", "cheer", "sleep", "react"] as const) {
          act(() => root.render(<Companion kind={kind} colour={colour as never} size={40} max={48} level={12}
                                           grow={false} state={state} still idle="rest" />));
          const svg = host.querySelector("svg")!;
          expect([kind, colour, state, svg.classList.contains("cmp-still")]).toEqual([kind, colour, state, true]);
          expect(svg.classList.contains("cmp-grow")).toBe(false);
        }
      }
    }
    // an animated figure (a special played with animated markup) is not still
    act(() => root.render(<Companion kind="panda" colour="gilded" size={40} grow={false} state="react" still={false} />));
    expect(host.querySelector("svg")!.classList.contains("cmp-still")).toBe(false);
    expect(host.querySelector("svg")!.classList.contains("cmp-react")).toBe(true);
  });

  it("under Reduce Motion a reaction is drawn still, its moment left out", () => {
    act(() => root.render(<Companion kind="lamb" colour="newyear" size={120} state="react" still />));
    const svg = host.querySelector("svg")!;
    expect(svg.classList.contains("cmp-react")).toBe(false);
    expect(svg.querySelector(".cmp-petals2, .cmp-dizzy")).toBeNull();
  });
});
