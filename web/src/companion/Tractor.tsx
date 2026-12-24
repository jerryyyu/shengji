// The Little Tractor, drawn in its 400-unit box from the companion design's
// art, flattened for the app: gradients only, no SVG filters. The drawing is
// one string builder: the figure inlines it (its poses animate its parts),
// and the portrait is the same drawing as an image, one cached data URL per
// colour, so a column of portraits is a column of <img>s. The colour is a
// palette swap (`palette.ts`).
import { createElement } from "react";
import type { ReactNode } from "react";
import { TRACTOR_COLOURS } from "./palette";
import type { TractorColour, TractorColourId } from "./palette";
import { riderMarkup } from "./TractorRider";
import { confetti, edge, eye, groundShadow, puff, sharedDefs } from "./rig";
import type { CharPose } from "./rig";

export type Eyes = "open" | "sleep";

/** The blue-and-white scrollwork: one curl, placed four times. */
const CURL = "M0 0c7-11 25-8 24 5c-1 11-17 12-18 2c0-6 7-8 10-4";
const CURLS: readonly (readonly [number, number, number, number])[] = [
  [104, 226, 0, 0.7], [138, 240, 160, 0.6], [214, 200, 20, 0.6], [300, 262, 190, 0.55],
];

const CAB = "M92 118Q92 96 116 96H206Q228 96 228 118V258H92Z";
const BONNET = "M196 178H308Q354 178 356 222V262Q356 284 336 284H196Z";
const ROOF = "M74 100Q72 74 98 74H224Q250 74 248 100Q248 108 240 108H82Q74 108 74 100Z";
const GUARD = "M60 252A82 82 0 0 1 218 246";

const colourOf = (id: TractorColourId): TractorColour => TRACTOR_COLOURS[id] ?? TRACTOR_COLOURS.red;

/** A tyre with lugs, a dark sidewall, a dished gold hub and its bolts; `lugs` go round it. The lugs and the bolts
 *  turn (`cmp-wheel`) from the angle it last stopped at (`cmp-hub`), under a light that stays where it is. */
function wheel(cx: number, cy: number, r: number, id: string, lugs: number): string {
  const f1 = (v: number) => v.toFixed(1);
  const lug = (2 * Math.PI * (r - 5)) / lugs;
  const bolts = Array.from({ length: 5 }, (_, i) => {
    const a = (i * 2 * Math.PI) / 5 - 0.6;
    return `<circle cx="${f1(cx + r * 0.33 * Math.cos(a))}" cy="${f1(cy + r * 0.33 * Math.sin(a))}" r="${f1(r * 0.055)}"/>`;
  }).join("");
  const at = r > 60 ? "b" : "f";
  const turning = (inner: string) => `<g class="cmp-hub cmp-hub-${at}"><g class="cmp-wheel cmp-wheel-${at}">${inner}</g></g>`;
  const disc = (k: number, fill: string) => `<circle cx="${cx}" cy="${cy}" r="${f1(r * k)}" fill="${fill}"/>`;
  return `<circle cx="${cx}" cy="${cy}" r="${r - 5}" fill="url(#tyre-${id})"/>`
    + turning(`<circle cx="${cx}" cy="${cy}" r="${r - 5}" fill="none" stroke="#2a2128" stroke-width="10" stroke-dasharray="${(lug * 0.62).toFixed(2)} ${(lug * 0.38).toFixed(2)}"/>`)
    + `<path d="M${f1(cx - r * 0.74)} ${f1(cy - r * 0.22)}A${f1(r * 0.77)} ${f1(r * 0.77)} 0 0 1 ${f1(cx + r * 0.1)} ${f1(cy - r * 0.76)}" fill="none" stroke="#fff" stroke-width="${f1(r * 0.075)}" stroke-linecap="round" opacity=".28"/>`
    + disc(0.56, "#120b10") + disc(0.5, `url(#gold-${id})`) + disc(0.41, `url(#dish-${id})`)
    + turning(`<g fill="#8a5516">${bolts}</g>`) + `<circle cx="${cx}" cy="${cy}" r="${f1(r * 0.17)}" fill="url(#gold-${id})" stroke="#8a5516" stroke-width="2.4"/>`;
}

/** The Tractor's shapes in its 400 box, as SVG markup. `id` keeps its
 *  gradient ids apart from another drawing's on the same page; `detail` adds
 *  the scrollwork, which is noise under 40 px; `puffs` draws the
 *  exhaust smoke; `rider` seats the farm kid at the window (`TractorRider.tsx`);
 *  the waist stripe is the colour's own. Its signature reaction is the
 *  wheelie: it rears up on its big wheel in three clouds of exhaust and
 *  slams back down in dust; drawn still, it holds the wheelie. */
export function tractorMarkup(colour: TractorColourId, id: string, { eyes = "open", detail = true, puffs = true, shadow = true, rider = false, pose = "idle", still = false }: {
  eyes?: Eyes; detail?: boolean; puffs?: boolean; shadow?: boolean; rider?: boolean; pose?: CharPose; still?: boolean;
} = {}): string {
  const p = colourOf(colour);
  const r = rider ? riderMarkup(p, id, { pose, still }) : null;
  const lg = (name: string, stops: readonly string[]) =>
    `<linearGradient id="${name}-${id}" x1="0" y1="0" x2="1" y2="1">${stops.map((c, i) =>
      `<stop offset="${stops.length === 3 ? [0, 0.6, 1][i] : i}" stop-color="${c}"/>`).join("")}</linearGradient>`;
  const defs = `<defs>${sharedDefs(id)}${lg("dish", ["#b9781f", "#eeb94f", "#ffe9a8"])}${lg("lamp", ["#fffdf0", "#ffe08a", "#e2a23c"])}${lg("body", p.body)}${lg("roof", ["#fffdf7", "#fdf1dc", "#f1dcc0"])}${lg("glass", ["#e9fbff", "#8fc6d6"])}`
    + `${lg("tyre", ["#6a5e68", "#2a2128"])}${lg("gold", ["#ffe9a8", "#eeb94f", "#b9781f"])}`
    + `${r ? r.defs : ""}</defs>`;
  const motif = p.motif && detail
    ? `<g fill="none" stroke="#2a4fb0" stroke-width="3" stroke-linecap="round" opacity=".9">${CURLS.map(([x, y, r, s]) =>
      `<path transform="translate(${x} ${y}) rotate(${r}) scale(${s})" d="${CURL}"/>`).join("")}<path d="M96 250q12-8 24 0M236 268q10-7 20 0"/></g>`
    : "";
  const react = pose === "react";
  const cloud = (cls: string, cx: number, cy: number, r: number, fill: string) =>
    `<path class="${cls}" d="${puff(cx, cy, r, r * 0.82, 6, 0.4, 0.62)}" fill="${fill}"/>`;
  const smoke = react ? cloud("cmp-smoke cmp-smoke1", 178, 34, 32, "#fff8ea") + cloud("cmp-smoke cmp-smoke2", 150, 24, 36, "#fff8ea")
    + cloud("cmp-smoke cmp-smoke3", 198, 50, 26, "#fff8ea") : "";
  const dust = react && !still ? cloud("cmp-dust cmp-dust-l", 84, 336, 24, "#efe3cd") + cloud("cmp-dust cmp-dust-r", 350, 338, 22, "#efe3cd") : "";
  const reared = still && react;
  return defs + (shadow ? groundShadow(id, 204, 142) : "")
    + (reared ? `<g transform="translate(14 0) rotate(-24 140 354)">` : "") + `<g class="cmp-body">`
    + `<rect x="284" y="100" width="24" height="92" rx="7" fill="url(#tyre-${id})"/><rect x="278" y="92" width="36" height="16" rx="8" fill="#5a4e58"/><path d="M291 114v58" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".4"/>`
    + (puffs ? `<g fill="#fff8ea"><circle class="cmp-puff cmp-puff1" cx="300" cy="72" r="13"/><circle class="cmp-puff cmp-puff2" cx="318" cy="52" r="10"/><circle class="cmp-puff cmp-puff3" cx="328" cy="34" r="6.5"/></g>` : "")
    + `<path d="${CAB}" fill="url(#body-${id})"/><path d="${CAB}" fill="url(#form-${id})"/>`
    // the bonnet: lit along its top, dark under it, with a rounded nose
    + `<path d="${BONNET}" fill="${p.hood}"/><path d="${BONNET}" fill="url(#form-${id})"/>` + edge(BONNET, id, 6)
    + `<path d="M238 186H314Q336 187 342 204" fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round" opacity=".55"/>`
    + `<path d="M92 104H228V120H92Z" fill="#1a0410" opacity=".3"/>`
    + `<path d="${ROOF}" fill="${p.roof ?? `url(#roof-${id})`}"/><path d="${ROOF}" fill="url(#form-${id})" opacity=".8"/>`
    + `<rect x="106" y="114" width="108" height="70" rx="15" fill="#1a0410" opacity=".32"/><rect x="112" y="118" width="96" height="62" rx="12" fill="url(#glass-${id})"/>`
    + (r ? r.inside : "")
    + `<path d="M124 170L158 124h18L142 170Z" fill="#fff" opacity="${r ? ".3" : ".55"}"/>`
    + `<path d="M92 196H228" stroke="${p.stripe ?? `url(#gold-${id})`}" stroke-width="5"/>${motif}`
    // the lamp on its nose
    + `<ellipse cx="354" cy="238" rx="13" ry="19" fill="#8a5516"/><ellipse cx="357" cy="238" rx="9.5" ry="15" fill="url(#lamp-${id})"/>`
    + `<ellipse cx="238" cy="248" rx="15" ry="10" fill="#ffb0a0" opacity=".6"/><ellipse cx="330" cy="250" rx="13" ry="9" fill="#ffb0a0" opacity=".5"/>`
    + eye(257, 222, eyes, id, { k: 1.14 }) + eye(311, 222, eyes, id, { k: 1.08 })
    + `<path d="M273 247q11 12 22 0" fill="none" stroke="#2b1713" stroke-width="5.4" stroke-linecap="round"/>`
    // the mudguard over the big wheel
    + wheel(306, 308, 46, id, 11) + wheel(140, 282, 72, id, 15)
    + `<path d="${GUARD}" fill="none" stroke="#1a0410" stroke-width="22" stroke-linecap="round" opacity=".35" transform="translate(0 6)"/><path d="${GUARD}" fill="none" stroke="${p.hood}" stroke-width="20" stroke-linecap="round"/>`
    + `<path d="M72 236A81 81 0 0 1 172 206" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".5"/>` + (r ? r.outside : "")
    + `</g>` + (reared ? `</g>` : "") + smoke + dust + (pose === "cheer" ? confetti(200, 170) : "");
}

/** An element of the drawing: its tag, its attributes, its children. */
export type ArtNode = [tag: string, attrs: Record<string, string>, children: ArtNode[]];

const TAG = /<(\/?)([a-zA-Z]+)((?:\s+[a-zA-Z][a-zA-Z0-9:-]*="[^"]*")*)\s*(\/?)>|([^<]+)/g;
const ATTR = /([a-zA-Z][a-zA-Z0-9:-]*)="([^"]*)"/g;

/** The builder's markup as elements. It reads only the markup this file
 *  writes (no entities, no comments), so the figure is drawn by React as
 *  elements, never as raw HTML. */
export function parseArt(markup: string): ArtNode[] {
  const root: ArtNode = ["", {}, []];
  const stack: ArtNode[] = [root];
  for (const m of markup.matchAll(TAG)) {
    const top = stack[stack.length - 1];
    if (m[5] !== undefined) {
      top[2].push(["#text", { text: m[5] }, []]);
      continue;
    }
    if (m[1]) {
      stack.pop();
      continue;
    }
    const attrs: Record<string, string> = {};
    for (const a of m[3].matchAll(ATTR)) attrs[a[1]] = a[2];
    const node: ArtNode = [m[2], attrs, []];
    top[2].push(node);
    if (!m[4]) stack.push(node);
  }
  return root[2];
}

const REACT_NAMES: Record<string, string> = { class: "className", "clip-path": "clipPath" };
const camel = (name: string) => REACT_NAMES[name] ?? name.replace(/-([a-z])/g, (_, c: string) => c.toUpperCase());

/** The elements as React nodes. */
export function renderArt(nodes: ArtNode[]): ReactNode[] {
  return nodes.map(([tag, attrs, children], i) => {
    if (tag === "#text") return attrs.text;
    const props: Record<string, string | number> = { key: i };
    for (const [k, v] of Object.entries(attrs)) props[camel(k)] = v;
    return createElement(tag, props, ...renderArt(children));
  });
}

const portraits = new Map<string, string>();

/** The round portrait as a data URL: the whole Tractor, a little smaller, on
 *  its colour's ground, clipped to a disc. The textures are drawn at every size, as at the table. */
export function tractorPortraitUrl(colour: TractorColourId, _small: boolean): string {
  const key = colour;
  let url = portraits.get(key);
  if (!url) {
    const p = colourOf(colour);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="4 9 392 392">`
      + `<defs><linearGradient id="disc" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${p.disc[0]}"/><stop offset="1" stop-color="${p.disc[1]}"/></linearGradient>`
      + `<clipPath id="clip"><circle cx="200" cy="205" r="196"/></clipPath></defs>`
      + `<g clip-path="url(#clip)"><rect x="4" y="9" width="392" height="392" fill="url(#disc)"/>`
      + `<g transform="translate(30 44) scale(.86)">${tractorMarkup(colour, "p", { detail: true, puffs: false, shadow: false, rider: true })}</g></g></svg>`;
    url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    portraits.set(key, url);
  }
  return url;
}
