// @vitest-environment node
/// <reference types="node" />
// Guards interface-feel rules that jsdom cannot render, as literal lists: no
// transition on every property, live numbers in fixed-width digits, a press
// state on every listed control, and a 44px tap on every listed control in
// every state the CSS draws it (drawn, or drawn plus an invisible extender),
// but for the named exceptions. A new control joins its list.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { cssTokens, resolveVars } from "./cssTokens";

const files = ["./tokens.css", "./site/chrome.css", "./index.css", "./queue/playLines.css", "./components/ChatPanel.css", "./watch/watch.css", "./watch/panel.css", "./ladder/live.css"];
const sources = files.map((f) => readFileSync(new URL(f, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, ""));
const css = sources.join("\n");

type Rule = { sels: string[]; body: string };
/** Every innermost rule, its selector list split on top-level commas. */
const rules: Rule[] = (() => {
  const out: Rule[] = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  for (let m = re.exec(css); m; m = re.exec(css)) {
    const sels: string[] = [];
    let depth = 0;
    let cur = "";
    for (const ch of m[1].trim().replace(/\s+/g, " ")) {
      if (ch === "(") depth++;
      if (ch === ")") depth--;
      if (ch === "," && depth === 0) { sels.push(cur.trim()); cur = ""; } else cur += ch;
    }
    sels.push(cur.trim());
    out.push({ sels, body: m[2].replace(/\s+/g, " ") });
  }
  return out;
})();
const reduced = (() => {
  const blocks: string[] = [];
  const re = /@media \(prefers-reduced-motion: reduce\) \{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}/g;
  for (let m = re.exec(css); m; m = re.exec(css)) blocks.push(m[1].replace(/\s+/g, " "));
  return blocks.join("\n");
})();
const bodies = (sel: string) => rules.filter((r) => r.sels.includes(sel)).map((r) => r.body);
const px = (v: string) => (v === "0" ? 0 : Number(/^(-?\d+(?:\.\d+)?)px$/.exec(v)?.[1] ?? NaN));
/** The control tokens in tokens.css, in px. */
const tokens: Record<string, number> = (() => {
  const all = cssTokens(sources[0]);
  return Object.fromEntries(Object.entries(all).filter(([n]) => n.startsWith("--ctl-"))
    .map(([n, v]) => [n, px(resolveVars(v, all))]).filter(([, v]) => !Number.isNaN(v)));
})();
/** Every drawn height a body declares, in px: a literal, or one of the control tokens. */
const drawnHeights = (body: string) =>
  [...body.matchAll(/(?:^|[ ;])(?:min-)?height: (?:(\d+)px|var\((--ctl-[\w-]+)\))/g)].map((m) => (m[1] ? Number(m[1]) : tokens[m[2]]));

/** Splits a declaration value on its top-level commas. */
const topLevel = (v: string) => {
  const out: string[] = [];
  let depth = 0;
  let cur = "";
  for (const ch of v) {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (ch === "," && depth === 0) { out.push(cur.trim()); cur = ""; } else cur += ch;
  }
  out.push(cur.trim());
  return out;
};
/** Properties whose change lays the page out again on every frame it animates. */
const LAYOUT = /^(?:(?:min-|max-)?(?:width|height)|margin(?:-\w+)?|padding(?:-\w+)?|top|left|right|bottom|inset(?:-\w+)?|flex(?:-basis|-grow|-shrink)?|gap|font-size|line-height|border(?:-\w+)?-width)$/;
const keyframes = [...css.matchAll(/@keyframes ([\w-]+) \{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}/g)]
  .map((m) => ({ name: m[1], props: [...m[2].matchAll(/([a-z-]+)\s*:/g)].map((p) => p[1]) }));

describe("transitions", () => {
  it("never animate every property", () => {
    expect(css).not.toMatch(/transition(-property)?:\s*all\b/);
  });

  it("never animate a layout property", () => {
    const moved = [...css.matchAll(/transition(?:-property)?:\s*([^;}]+)/g)]
      .flatMap((m) => topLevel(m[1]).map((t) => t.split(/\s+/)[0]))
      .filter((p) => LAYOUT.test(p));
    expect(moved).toEqual([]);
  });
});

describe("keyframes", () => {
  it("never animate a layout property", () => {
    expect(keyframes.filter((k) => k.props.some((p) => LAYOUT.test(p))).map((k) => k.name)).toEqual([]);
  });

  it("loop only on transform and opacity", () => {
    const loops = [...css.matchAll(/animation:\s*([^;}]+)/g)].flatMap((m) => topLevel(m[1]))
      .filter((a) => /\binfinite\b/.test(a)).map((a) => a.split(/\s+/)[0]);
    const cheap = /^(?:transform|translate|rotate|scale|opacity|offset|animation-timing-function)$/;
    const named = keyframes.filter((k) => loops.includes(k.name));
    expect(named.length).toBe(new Set(loops).size);
    expect(named.filter((k) => !k.props.every((p) => cheap.test(p))).map((k) => k.name)).toEqual([]);
  });

  // a looping pulse fades a layer drawn once; only these one-shot flashes repaint a shadow
  const SHADOW = ["level-pulse"];
  it("repaint a shadow only where listed", () => {
    expect(keyframes.filter((k) => k.props.includes("box-shadow")).map((k) => k.name)).toEqual(SHADOW);
  });
});

describe("hand cards", () => {
  it("never repaint a shadow per frame: choosing a card fades a layer drawn once", () => {
    // How to play's pictures move one step at a time and keep theirs
    const shadowed = rules.filter((r) => /transition(?:-property)?:[^;]*\bbox-shadow\b/.test(r.body))
      .flatMap((r) => r.sels).filter((x) => /\.card\b/.test(x));
    expect(shadowed).toEqual([".howto-frame .howto-cards .card", ".howto-felt .trick-cards .card"]);
    const layer = bodies(".hand .card::before").join(";");
    expect(layer).toContain("box-shadow: 0 0 0 2px var(--gold), var(--shadow-lift);");
    expect(layer).toContain("opacity: 0;");
    expect(layer).toContain("transition: opacity var(--dur-fast);");
    expect(bodies(".hand .card.selected::before").join(";")).toContain("opacity: 1;");
    expect(reduced).toContain(".hand .card::before");
  });

  it("a card that clips its face draws the chosen ring on itself, where the clip cannot hide it", () => {
    const ring = "box-shadow: 0 0 0 2px var(--gold), var(--shadow-lift);";
    const clipping = rules.filter((r) => /overflow: hidden/.test(r.body))
      .flatMap((r) => r.sels).filter((x) => /^\.card\.[\w-]+$/.test(x)).map((x) => x.slice(".card".length));
    expect(clipping).toEqual([".joker"]);
    for (const c of clipping) expect(bodies(`.hand .card${c}.selected`).join(";"), c).toContain(ring);
  });
});

describe("the timer ring", () => {
  const drains = keyframes.filter((k) => k.name.startsWith("ring-drain"));
  it("drains by one composited animation: two half rings turned by transform", () => {
    expect(drains.map((k) => k.name).sort()).toEqual(["ring-drain-l", "ring-drain-r"]);
    for (const k of drains) expect(k.props.every((p) => p === "transform"), k.name).toBe(true);
    const half = bodies(".timer-ring-half > span").join(";");
    expect(half).toContain("animation: var(--ring-total, 60s) linear var(--ring-at, 0s) both;");
    expect(bodies(".timer-ring-half.l > span").join(";")).toContain("animation-name: ring-drain-l;");
    expect(bodies(".timer-ring-half.r > span").join(";")).toContain("animation-name: ring-drain-r;");
    // nothing redraws the band's gradient as time passes
    expect(css).not.toMatch(/--ring-deg|conic-gradient/);
  });

  it("steps the drain once a second under Reduce Motion", () => {
    expect(reduced).toContain(".timer-ring-half > span { animation-timing-function: steps(var(--ring-steps, 30)); }");
  });
});

describe("live numbers", () => {
  const LIVE = [
    ".off-tag.counting", ".card-count", ".chat-badge", ".tp-chat-badge", ".play-presence",
    ".bury-points", ".table-pill", ".account-pill-rating", ".tp", ".me-spark-chip",
    ".lane-cell", ".points-bar-n", ".points-bar-80", ".lt",
  ];
  it.each(LIVE)("%s keeps fixed-width digits", (sel) => {
    expect(bodies(sel).some((b) => b.includes("font-variant-numeric: tabular-nums"))).toBe(true);
  });
});

describe("press feedback", () => {
  const SCALE = [
    ".btn", ".tp-primary", ".tp-secondary", ".tp-invite", ".table-pill", ".reconnect-retry",
    ".leave-sheet-actions button", ".heard-option",
  ];
  const DIM = [
    ".tabbar-item", ".topbar-tab", ".segmented-btn", ".howto-link", "button.tp-seat", ".tp-chat", ".tp-settings",
    ".play-mode-opt", ".chat-quick-btn", "button.q-link", ".account-pill", ".last-trick-close", ".rating-signin",
    ".heard-skip", ".lt-controls button", ".lt-tricks button",
  ];
  const active = (sel: string) => rules.filter((r) => r.sels.some((s) => s.startsWith(`${sel}:active`)));

  it.each(SCALE)("%s scales on press and stays still under Reduce Motion", (sel) => {
    expect(active(sel).some((r) => r.body.includes("transform: scale(0.97)"))).toBe(true);
    expect(reduced).toContain(`${sel}:active`);
  });

  it.each(DIM)("%s dims on press at once", (sel) => {
    expect(active(sel).some((r) => r.body.includes("opacity: 0.55") && r.body.includes("transition-duration: 0ms"))).toBe(true);
  });
});

// Play, Duo, Join, the code box, the table panel's Start and Leave, the round
// end's Next round and Leave game, How to play's Next, and the confirm sheet's
// two buttons take their height and radius from the control tokens, so a new
// control or a state override cannot bring a size of its own.
describe("controls", () => {
  const CONTROLS = [
    ".play-tab .btn.play-main", ".play-tab .btn.play-duo", ".play-tab .join-row .btn", ".play-tab .room-input",
    ".tp-primary", ".tp-secondary", ".round-end-actions > .btn.big", ".howto-buttons > .btn", ".leave-sheet-actions button",
    ".heard-option",
  ];
  // The main actions drawn in the shared gold, and the .primary ones among
  // them, which the green .btn.primary must not reach.
  const MAIN_PRIMARY = [
    ".round-end-actions > .btn.primary", ".howto-buttons > .btn.primary", ".btn.primary.name-edit-save",
    ".action-bar .btn.primary:where(:not(.bury-btn))",
  ];
  const MAIN = [".btn.gold", ...MAIN_PRIMARY];
  const GOLD_FACE = "background: linear-gradient(180deg, var(--gold-face-hi), var(--gold-face-lo));";

  it("the tokens: actions 52 tall, the mode switch 44, one radius of 14", () => {
    expect(tokens["--ctl-h"]).toBe(52);
    expect(tokens["--ctl-h-sm"]).toBe(44);
    expect(tokens["--ctl-r"]).toBe(14);
  });

  it.each(CONTROLS)("%s is var(--ctl-h) tall with var(--ctl-r) corners", (sel) => {
    expect(bodies(sel).some((b) => /(?:^|[ ;])(?:min-)?height: var\(--ctl-h\);/.test(b))).toBe(true);
    expect(bodies(sel).some((b) => b.includes("border-radius: var(--ctl-r);"))).toBe(true);
  });

  it.each(CONTROLS)("no rule that ends at %s sets a literal height or radius", (sel) => {
    const own = rules.filter((r) => r.sels.some((s) => s === sel || s.startsWith(`${sel}:`) || s.endsWith(` ${sel}`)));
    for (const r of own) {
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])(?:min-)?height: \d/);
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])border-radius: \d/);
    }
  });

  it("the primary gold is the gold action's and Start's alone: a dismissal in Play's place is neutral", () => {
    const gold = rules.filter((r) => r.body.includes("border: 1.5px solid var(--gold);") && r.body.includes("linear-gradient(180deg, var(--gold-face-hi), var(--gold-face-lo))"));
    expect(gold.length).toBeGreaterThan(0);
    for (const r of gold) for (const s of r.sels) expect(s === ".tp-primary" || /\.gold\b/.test(s.replace(/:not\([^)]*\)/g, "")), s).toBe(true);
    const neutral = rules.find((r) => r.sels.includes(".play-tab .btn.play-duo") && r.body.includes("background: var(--raised);"));
    expect(neutral?.sels).toContain(".play-tab .btn.play-main:where(:not(.gold))");
  });

  it("the shared gold rule names main actions only, and the green primary reaches none of them", () => {
    const shared = rules.find((r) => r.sels.includes(".btn.gold") && r.body.includes(GOLD_FACE));
    expect(shared?.sels).toEqual(MAIN);
    expect(shared?.body).toContain("border-color: var(--gold);");
    expect(shared?.body).toContain("color: var(--gold-ink);");
    // the green is .btn.primary's alone; each main .primary outranks it, at rest and on hover
    const green = rules.filter((r) => r.body.includes("var(--green-face-hi)") || r.body.includes("var(--green-face-hover-hi)"));
    expect(green.flatMap((r) => r.sels).sort()).toEqual([".btn.primary", ".btn.primary:hover:not(:disabled)"]);
    const hover = rules.find((r) => r.sels.includes(".btn.gold:hover:not(:disabled)"));
    for (const s of MAIN_PRIMARY) expect(hover?.sels, s).toContain(`${s}:hover:not(:disabled)`);
    // no other rule paints a gold face on something that is not a main action
    for (const r of rules.filter((x) => x.body.includes(GOLD_FACE))) {
      for (const s of r.sels) expect(MAIN.includes(s) || s === ".tp-primary" || /\.gold\b/.test(s), s).toBe(true);
    }
  });

  it("the round end's Leave game and the sheet's Stay are the raised neutral", () => {
    expect(bodies(".round-end-actions > .dialog-leave-btn").join(";")).toContain("background: var(--raised);");
    expect(bodies(".leave-sheet-actions .leave-sheet-stay").join(";")).toContain("background: var(--raised);");
    expect(bodies(".leave-sheet-actions .leave-sheet-leave.confirm-sheet-go").join(";")).toContain("border: 1.5px solid var(--gold);");
  });

  it("the table's action bar: 44 tall (the table is short), radius 14, 17 bold, on every layout's rule", () => {
    const bar = rules.filter((r) => r.sels.includes(".action-bar .btn"));
    expect(bar.length).toBeGreaterThan(0);
    expect(bar.some((r) => r.body.includes("min-height: var(--ctl-h-sm);") && r.body.includes("font-weight: 700;"))).toBe(true);
    for (const r of bar) {
      expect(r.body).toMatch(/min-height: var\(--ctl-h(-sm)?\);/);
      expect(r.body).toContain("border-radius: var(--ctl-r);");
    }
    // nothing that ends at an action-bar button brings a literal size of its own
    const endsAtButton = (s: string) => s.includes(".action-bar") && /^\.btn\b/.test(s.split(" ").at(-1)!) && !s.includes("::");
    for (const r of rules.filter((x) => x.sels.some(endsAtButton))) {
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])(?:min-)?height: \d/);
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])border-radius: \d/);
    }
  });

  it("Pass and Clear, Done and an ended game's Leave are the raised neutral; Your turn is raised with a gold label", () => {
    const neutral = rules.find((r) => r.sels.includes(".btn.secondary"));
    expect(neutral?.sels).toEqual([".btn.secondary", ".action-bar .btn:where(:not(.primary, .gold))"]);
    expect(neutral?.body).toContain("background: var(--raised);");
    const turn = bodies(".phase-play .action-bar .btn.primary.your-turn:disabled").join(";");
    expect(turn).toContain("background: var(--raised);");
    expect(turn).toContain("color: var(--gold);");
    expect(turn).not.toContain("border-color: var(--gold)");
    // the coach's line beside it is neutral, not gold
    expect(bodies(".hand-line.coach").join(";")).not.toMatch(/(?:^|[ ;])(border-)?color: var\(--gold\)/);
  });

  it("the Me and Leaderboard switch is the mode switch's 44px well: a 36px segment, 3px padding and the border", () => {
    const track = bodies(".segmented").join(";");
    expect(track).toContain("height: var(--ctl-h-sm);");
    expect(track).toContain("padding: 3px;");
    expect(track).toContain("border: 1px solid var(--edge);");
    expect(track).toContain("border-radius: var(--ctl-r);");
    expect(track).toContain("background: var(--well);");
    expect(bodies(".segmented-btn").join(";")).toContain("border-radius: calc(var(--ctl-r) - 4px);");
  });

  // The chat's field and Send, and a table setting's select, are 44 tall at
  // radius 14: the field and the select are dark wells, Send the raised
  // neutral. Only the keyboard-up tight chat row draws them smaller.
  const SMALL: Record<string, "well" | "raised"> = { ".chat-input input": "well", ".chat-input .btn": "raised", ".tp-set select": "well" };
  const TIGHT = /^\.chat-panel\.chat-tight /;
  it.each(Object.keys(SMALL))("%s is var(--ctl-h-sm) tall with var(--ctl-r) corners, in its look", (sel) => {
    const own = bodies(sel).join(";");
    expect(own).toContain("min-height: var(--ctl-h-sm);");
    expect(own).toContain("border-radius: var(--ctl-r);");
    if (SMALL[sel] === "well") {
      expect(own).toContain("border: 1px solid var(--edge);");
      expect(own).toMatch(/background(?:-color)?: var\(--well\);/);
    } else {
      expect(own).toContain("border-color: var(--edge-raised);");
      expect(own).toContain("background: var(--raised);");
    }
    const others = rules.filter((r) => r.sels.some((x) => (x === sel || x.startsWith(`${sel}:`) || x.endsWith(` ${sel}`)) && !TIGHT.test(x)));
    for (const r of others) {
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])(?:min-)?height: \d/);
      expect(r.body, r.sels.join(", ")).not.toMatch(/(?:^|[ ;])border-radius: \d/);
    }
  });

  it.each([".chat-input input", ".tp-set select"])("%s keeps a 2px keyboard focus ring, and no rule takes it away", (sel) => {
    expect(bodies(`${sel}:focus-visible`).join(";")).toContain("outline: 2px solid var(--gold);");
    const focus = rules.filter((r) => r.sels.some((x) => x === `${sel}:focus` || x === `${sel}:focus-visible`));
    for (const r of focus) expect(r.body, r.sels.join(", ")).not.toMatch(/outline: (?:none|0)/);
  });

  it("the setting's select keeps the system's indicator in forced colors, where the drawn caret is dropped", () => {
    // every forced-colors block, in any of the style files: the round end's ladder has its own
    const block = [...css.matchAll(/@media \(forced-colors: active\) \{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g)]
      .map((m) => m[0]).join("\n");
    expect(block).toMatch(/\.tp-set select \{[^}]*appearance: auto;/);
    expect(bodies(".tp-set select").join(";")).toContain("appearance: none;");
  });

  it("the chat's quick phrases stay pills", () => {
    expect(bodies(".chat-quick-btn").join(";")).toContain("border-radius: var(--r-pill);");
  });

  it("the felt's Last trick is drawn 32 tall at radius 10 and 13px, in every table layout but the tablet's 44", () => {
    const own = bodies(".last-trick-btn").join(";");
    expect(own).toContain("min-height: 32px;");
    expect(own).toContain("border-radius: calc(var(--ctl-r) - 4px);");
    expect(own).toContain("font-size: var(--fs-13);");
    const drawn = rules.flatMap((r) => r.sels.filter((x) => x === ".last-trick-btn" || x.endsWith(" .last-trick-btn")).flatMap(() => drawnHeights(r.body)));
    expect([...new Set(drawn)].sort()).toEqual([32, 44]);
  });

  it("the mode switch's track is a 44px well: a 36px segment, 3px padding and the border", () => {
    const opt = bodies(".play-mode-opt").flatMap(drawnHeights);
    const track = bodies(".play-mode").join(";");
    expect(opt).toContain(36);
    expect(track).toContain("padding: 3px;");
    expect(track).toContain("border: 1px solid var(--edge);");
    expect(track).toContain("border-radius: var(--ctl-r);");
    expect(36 + 2 * 3 + 2 * 1).toBe(tokens["--ctl-h-sm"]);
  });
});

describe("the rating chart", () => {
  it("scrubs on a horizontal drag and leaves a vertical one to scroll the page", () => {
    expect(bodies(".me-spark").some((b) => b.includes("touch-action: pan-y"))).toBe(true);
  });
  it("draws no motion to remove under Reduce Motion: the guide and dot jump", () => {
    for (const sel of [".me-spark", ".me-spark-guide", ".me-spark-dot", ".me-spark-chip", ".me-spark.scrubbing .me-spark-dot"]) {
      expect(bodies(sel).join(";")).not.toMatch(/transition|animation/);
    }
  });
});

describe("tap targets", () => {
  // controls drawn at 44px or more
  const DRAWN = [".tp-primary", ".tp-secondary", ".tp-seat", ".tp-invite", ".q-link", ".leave-sheet-actions button", ".app-store-badge",
    ".play-tab .howto-link", ".me-spark", ".heard-option", ".heard-skip", ".lt-controls button", ".lt-tricks button", ".lt-time"];
  it.each(DRAWN)("%s is drawn at least 44px tall", (sel) => {
    const h = bodies(sel).flatMap(drawnHeights);
    expect(h.length).toBeGreaterThan(0);
    expect(Math.min(...h)).toBeGreaterThanOrEqual(44);
  });

  // Smaller controls: each state's drawn height is read from every rule whose
  // selector ends at the control (".x", ".state .x"), so a state override
  // that shrinks the control is measured, not assumed.
  const EXTENDED = [
    ".last-trick-btn", ".reconnect-retry", ".play-mode-opt", ".tp-settings", ".btn.join-leave",
    ".table-pill", ".last-trick-close", ".chat-quick-btn", ".account-pill", ".segmented-btn", ".rating-signin",
    ".watch-ctl", ".wp-seg button", ".watch-tab", ".watch-kitty", ".play-presence-watch",
  ];
  // States drawn under 44px on purpose, each with its reason.
  const EXCEPTIONS: Record<string, string> = {
    // the keyboard-up compact chat has no height to spare: its 30px chips sit
    // under a 4px row padding and the scrolling row clips the extender there
    ".chat-panel.chat-short .chat-quick-btn": "compact chat, about 35px",
  };
  // An extender inside a scrolling row is clipped at the row's padding box,
  // so it reaches no further than that padding.
  const CLIPPED: Record<string, string> = { ".chat-quick-btn": ".chat-quick" };
  // A control stretched to its track draws the track's height less its padding.
  const TRACK: Record<string, string> = { ".segmented-btn": ".segmented" };

  const heights = (sel: string) =>
    rules.flatMap((r) => r.sels.filter((s) => s === sel || s.endsWith(` ${sel}`)).flatMap((s) =>
      drawnHeights(r.body).map((px) => ({ state: s, px }))));
  const box = (v: string) => {
    const n = v.trim().split(" ").map(px);
    return { top: n[0], bottom: n.length >= 3 ? n[2] : n[0] };
  };

  it.each(EXTENDED)("%s reaches 44px with an invisible extender in every state", (sel) => {
    const ext = [`${sel}::after`, `${sel}::before`].flatMap(bodies).find((b) => /position: absolute/.test(b) && /inset:/.test(b));
    expect(ext, `${sel} has no extender`).toBeDefined();
    expect(ext).toContain('content: ""');
    expect(bodies(sel).some((b) => /position: (relative|absolute)/.test(b))).toBe(true);
    const { top, bottom } = box(/inset: ([^;]+);/.exec(ext!)![1]);
    const row = CLIPPED[sel];
    if (row) {
      const pad = bodies(row).map((b) => /(?:^|[ ;])padding: ([^;]+);/.exec(b)?.[1]).find(Boolean);
      expect(pad, `${row} has no padding`).toBeDefined();
      const p = box(pad!);
      expect(-top).toBeLessThanOrEqual(p.top);
      expect(-bottom).toBeLessThanOrEqual(p.bottom);
    }
    const track = TRACK[sel];
    const states = track
      ? heights(track).map((h) => {
          const pad = bodies(h.state).map((x) => /(?:^|[ ;])padding: ([^;]+);/.exec(x)?.[1]).find(Boolean);
          const p = pad ? box(pad) : { top: 0, bottom: 0 };
          return { state: `${h.state} ${sel}`, px: h.px - p.top - p.bottom };
        })
      : heights(sel);
    expect(states.length, `${sel} has no drawn height`).toBeGreaterThan(0);
    for (const { state, px: drawn } of states) {
      if (state in EXCEPTIONS) continue;
      expect(drawn - top - bottom, `${state} at ${drawn}px`).toBeGreaterThanOrEqual(44);
    }
  });

  it.each(Object.keys(EXCEPTIONS))("%s is a drawn state of a listed control", (state) => {
    expect(EXTENDED.some((sel) => heights(sel).some((h) => h.state === state))).toBe(true);
  });
});

describe("the won game's crown", () => {
  it("flashes once only when the result comes in live, and stays still under Reduce Motion", () => {
    const raw = readFileSync(new URL("./index.css", import.meta.url), "utf8");
    const crown = /\n\.game-won-crown \{([^}]*)\}/.exec(raw)![1];
    expect(crown).not.toContain("animation");
    const flash = /\n\.game-won-crown\.flash \{([^}]*)\}/.exec(raw)![1];
    expect(flash).toContain("animation: crown-flash var(--dur-count) var(--ease-back) both");
    expect(raw).toContain("@keyframes crown-flash");
    expect(raw).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.game-won-crown\.flash \{ animation: none; \}/);
  });
});

describe("the live games beside the table", () => {
  it("stay one column whichever of the page's style sheets loads last", () => {
    const standings = readFileSync(new URL("./ladder/standings.css", import.meta.url), "utf8");
    const classes = (sel: string) => sel.match(/\.[a-z-]+/g)!.filter((name) => name !== ".four").length;
    const wide = [...standings.matchAll(/(\.scores[^\s{]*(?:, \.four\))?) \{ grid-template-columns: repeat/g)].map((m) => m[1]);
    const side = rules.find((r) => r.sels.some((sel) => sel.endsWith(".lt-side .scores")) && /grid-template-columns: minmax\(0, 1fr\);/.test(r.body))!;
    expect(wide.length).toBe(2);
    for (const sel of wide) expect(classes(side.sels[0])).toBeGreaterThan(classes(sel));
  });
});
