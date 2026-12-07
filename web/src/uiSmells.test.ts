// @vitest-environment node
/// <reference types="node" />
// The mechanical part of the "motivated" rule (docs/design/VISUAL.md, "Motivated
// elements"): no emoji used as decoration, no internals in what a player reads,
// and no animation on a badge or chip that does not mark a live state. Each list
// below is exact: an entry whose case is gone fails too, so the lists only shrink.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { MESSAGES } from "./i18n/messages";
import type { Message } from "./i18n/define";

const SRC = fileURLToPath(new URL(".", import.meta.url));

function walk(dir: string, keep: (name: string) => boolean): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (!name.startsWith("__")) out.push(...walk(p, keep));
    } else if (keep(name)) out.push(p);
  }
  return out;
}

const rel = (p: string) => relative(SRC, p).split("\\").join("/");

describe("no emoji as decoration", () => {
  // the X-ray panel is a hidden debug overlay a player never opens
  const SKIP = new Set(["components/XrayPanel.tsx"]);
  // card suits are the game's own symbols, in any text
  const SUITS = new Set(["♠", "♥", "♦", "♣"]);
  /** `file char` → why the mark is there. */
  const ALLOWED: Record<string, string> = {
    "components/Table.tsx 👑": "marks the banker's seat, a game state",
    "components/RoundEndModal.tsx 👑": "marks the team that won the game on its level lane",
    "components/ReplayView.tsx 👑": "marks the banker's seat in a replay",
    "watch/WatchScreen.tsx 👑": "marks the banker's seat for a spectator",
    "howto/HowTo.tsx 👑": "the banker's mark as the table draws it, taught in How to play",
    "components/Card.tsx ★": "the joker's star, part of the card face",
    "guides/cards.ts ★": "the joker's star on a guide's drawn card",
    "components/SettingsList.tsx ✓": "marks the chosen language",
    "queue/TablePanel.tsx ✓": "marks a seat that is ready",
  };
  /** Marks still to replace, each with its proposed fix; the fix removes the
   *  entry. */
  const KNOWN: Record<string, string> = {
    "components/Table.tsx 💬": "chat button: a currentColor SVG speech bubble from icons.svg",
    "components/Leaderboard.tsx 🔥": "day streak: the number alone, or one SVG mark shared with Me",
    "components/GuestChip.tsx ✎": "name chip: an SVG pencil, or no glyph (the chip itself is the control)",
    "components/AccountChip.tsx ✎": "name chip: the same SVG pencil as GuestChip",
    "components/GuestChip.tsx 🎲": "random-name button: an SVG die",
    "components/ReplayView.tsx ⏮": "replay controls: one SVG set (first, back, play, next)",
    "components/ReplayView.tsx ◀": "replay controls: one SVG set",
    "components/ReplayView.tsx ▶": "replay controls: one SVG set",
    "components/ReplayView.tsx ⏭": "replay controls: one SVG set",
    "guides/interactive.ts ▶": "guide play button: the same SVG play mark",
  };
  const PICTO = /\p{Extended_Pictographic}|[\u2700-\u27BF]|\uFE0F/gu;

  it("only the suits, the listed state marks and the known cases appear in UI source", () => {
    const found = new Set<string>();
    for (const f of walk(SRC, (n) => /\.tsx?$/.test(n) && !/\.test\.tsx?$/.test(n) && !n.endsWith(".d.ts"))) {
      const file = rel(f);
      if (SKIP.has(file)) continue;
      const code = readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
      for (const m of code.matchAll(PICTO)) if (!SUITS.has(m[0])) found.add(`${file} ${m[0]}`);
    }
    const unlisted = [...found].filter((k) => !(k in ALLOWED) && !(k in KNOWN));
    expect(unlisted, "Emoji decorate; use an SVG icon in currentColor (VISUAL.md, 'Motivated elements')").toEqual([]);
    const stale = [...Object.keys(ALLOWED), ...Object.keys(KNOWN)].filter((k) => !found.has(k));
    expect(stale, "This mark is gone: remove its entry").toEqual([]);
  });
});

describe("no internals in UI strings", () => {
  // commit and build hashes, policy and lineage ids, environment names, and
  // words about how the app is made rather than the game
  const LEAKS: [string, RegExp][] = [
    ["hash", /\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b/],
    ["policy or bot id", /\bpv-[\w-]+|\b(?:R\d{2,}|RT\d+|S\d{3})\b|\b(?:smartbot|mcts|udv)\b/i],
    ["environment name", /\b(?:SHENGJI|VITE)_[A-Z_]+/],
    ["machinery", /\b(?:LLM|GPT|prompts?|agents?|debug|TODO|FIXME|XXX|lorem|undefined|null|NaN|stack ?trace|traceback|exception)\b/i],
  ];
  const ARGS = new Proxy({}, { get: () => 2 }) as Record<string, number>;
  const text = (m: Message) => (typeof m === "function" ? m(ARGS) : m);

  it("no message in any language names a hash, an id, an environment or the machinery", () => {
    const strings = Object.entries(MESSAGES).flatMap(([key, entry]) =>
      (["en", "zh", "hant"] as const).map((lang) => [`${key} (${lang}`, text(entry[lang])] as const));
    const hits = strings.flatMap(([where, s]) => LEAKS.filter(([, re]) => re.test(s)).map(([what]) => `${where}, ${what}): ${s}`));
    expect(hits, "Player copy names the game, not the code behind it (VISUAL.md, 'Motivated elements')").toEqual([]);
  });
});

describe("no animation on a badge or chip at rest", () => {
  /** selector → the live state its motion marks. */
  const LIVE: Record<string, string> = {
    ".nearby-link-dot.reconnecting": "pulses only while the Nearby link reconnects",
    ".level-chip.level-up": "one pulse as a team's level rises",
    ".trick-play.winner .win-tag": "pops once as the trick's winner is known",
    ".howto-visual .level-chip": "pops as the How to play demo reaches that level",
    ".howto-ladder .team-dot": "pops as the How to play demo moves the team",
  };
  const BADGE = /\.[\w-]*(?:badge|chip|pill|tag|dot)(?![\w])/;

  it("only the listed live states animate a badge, chip, pill, tag or dot", () => {
    const found = new Set<string>();
    for (const f of walk(SRC, (n) => n.endsWith(".css"))) {
      const css = readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
      for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        const anim = /(?:^|[;\s])animation(?:-name)?\s*:\s*([^;]+)/.exec(m[2]);
        if (!anim || /^\s*none\b/.test(anim[1])) continue;
        m[1].trim().replace(/\s+/g, " ").split(/\s*,\s*/).filter((sel) => BADGE.test(sel)).forEach((sel) => found.add(sel));
      }
    }
    const unlisted = [...found].filter((s) => !(s in LIVE));
    expect(unlisted, "A badge or chip moves only while its state changes (VISUAL.md, 'Motivated elements')").toEqual([]);
    expect(Object.keys(LIVE).filter((s) => !found.has(s)), "This rule is gone: remove its entry").toEqual([]);
  });
});
