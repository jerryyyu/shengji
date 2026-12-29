// The Bun (包子), a free companion, drawn in its 400-unit box on the
// characters' rig (`rig.ts`): gradients only, no SVG filters. A round pleated bun
// in a bamboo steamer. The colour is a palette swap (`storePalette.ts`).
// Its signature reaction is the pop: the bun squashes down, shoots out of
// the steamer on a burst of steam, turns once in the air and drops back in.
import { BUN_COLOURS } from "./storePalette";
import type { BunColour, BunColourId } from "./storePalette";
import { ball, bits, confetti, dataUrl, edge, eye, glow, groundShadow, part, portraitSvg, puff, ramp, sharedDefs } from "./rig";
import type { CharOpts, CharPose, EyeMode } from "./rig";

/** A colour by id, or a palette given whole (the CSS-variable master passes one). */
const colourOf = (c: BunColourId | BunColour): BunColour => (typeof c === "string" ? BUN_COLOURS[c] ?? BUN_COLOURS.plain : c);

/** Where the sleeping z rises from. */
export const BUN_Z: readonly [number, number] = [308, 76];

const FACE: Record<CharPose, { eyes: EyeMode; mouth: "smile" | "open" | "rest" }> = {
  idle: { eyes: "open", mouth: "smile" },
  hop: { eyes: "open", mouth: "smile" },
  cheer: { eyes: "happy", mouth: "open" },
  react: { eyes: "happy", mouth: "open" },
  sleep: { eyes: "sleep", mouth: "rest" },
};

/** Each part's place in a pose drawn still: the peak of its animation. Sleep
 *  is always drawn this way; it has no moving limbs. */
const STILL: Partial<Record<CharPose, Record<string, string>>> = {
  hop: { head: "translate(0 -12)" },
  cheer: { head: "translate(0 -30)", armL: "rotate(120 100 236)", armR: "rotate(-120 280 236)" },
  react: { head: "translate(0 -90)", armL: "rotate(120 100 236)", armR: "rotate(-120 280 236)" },
  sleep: { head: "translate(190 282) scale(1.04 .95) translate(-190 -282)" },
};

/** The Bun's shapes in its 400 box, as SVG markup. `id` keeps its gradient
 *  ids apart from another drawing's on the same page. */
export function bunMarkup(colour: BunColourId | BunColour, id: string, { pose = "idle", detail = true, shadow = true, still = false }: CharOpts = {}): string {
  const p = colourOf(colour);
  const face = FACE[pose];
  const at = (still || pose === "sleep" ? STILL[pose] : undefined) ?? {};
  const u = (name: string) => `url(#${name}-${id})`;

  const defs = `<defs>${sharedDefs(id)}${ball("dough", id, p.dough, [0.38, 0.26, 0.82])}`
    + ramp("bamboo", id, p.steamer, [0, 0, 1, 0]) + glow("blush", id, p.blush, 0.9, 0.3) + glow("ao", id, "#4a2a1c", 0.42) + `</defs>`;

  // a steam cloud on a spoke of the steamer's rim; its keyframes slide it along the spoke
  const jet = (a: number, r: number, late = false) => `<g transform="rotate(${a} 190 276)">`
    + `<path class="cmp-jet${late ? " cmp-jet-b" : ""}" d="${puff(190, 176, r, r * 0.84, 6, 0.3, 0.62)}" fill="#fff" opacity=".92"/></g>`;
  const burst = pose === "react"
    ? jet(-72, 34) + jet(-40, 28, true) + jet(40, 28, true) + jet(72, 34)
      + bits("cmp-pop", 190, 130, 140, 5, ["#ffd76a", "#fff6e6", p.blush], -150, -30, 1.5) : "";
  const steam = pose === "idle"
    ? `<g fill="#fff" opacity=".85"><circle class="cmp-puff cmp-puff1" cx="150" cy="78" r="14"/><circle class="cmp-puff cmp-puff2" cx="190" cy="58" r="11"/><circle class="cmp-puff cmp-puff3" cx="228" cy="76" r="8"/></g>` : "";
  const mouth = face.mouth === "open"
    ? `<path d="M178 218q12 5 24 0q-2 16-12 16q-10 0-12-16z" fill="#8a3038"/><path d="M183 228q7-4 14 0q-3 6-7 6q-4 0-7-6z" fill="#f08a8a"/>`
    : face.mouth === "rest" ? `<path d="M184 220q6 4 12 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`
      : `<path d="M178 218q12 10 24 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`;
  const dough = "M190 92C216 92 226 104 244 114C284 136 306 172 306 218C306 264 260 286 190 286C120 286 74 264 74 218C74 172 96 136 136 114C154 104 164 92 190 92Z";
  // the folds: each a crescent of shade with its own lit lip, gathered into the knot
  const fold = (x: number, y: number, bend: number, w: number) => `<path d="M190 104Q${190 + bend} 106 ${x} ${y}Q${190 + bend - w} ${118 + w * 0.4} 190 104Z" fill="${p.pleat}"/>`
    + `<path d="M${190 + (x - 190) * 0.18} 112Q${190 + bend + 4} 110 ${x + (x < 190 ? -5 : 5)} ${y - 5}" fill="none" stroke="${p.dough[0]}" stroke-width="4" stroke-linecap="round" opacity=".9"/>`;
  const bun = `<path d="${dough}" fill="${u("dough")}"/>` + edge(dough, id)
    // the basket's shade on its foot, while it sits in the basket
    + (pose === "react" || pose === "cheer" ? "" : `<ellipse cx="190" cy="278" rx="100" ry="15" fill="${u("ao")}"/>`)
    + fold(112, 152, -46, -15) + fold(148, 170, -30, -13) + fold(190, 164, 7, 13) + fold(232, 170, 30, 13) + fold(268, 152, 46, 15)
    + `<path d="M168 102C164 86 178 76 190 76C202 76 216 86 212 102C206 111 174 111 168 102Z" fill="${u("dough")}" stroke="${p.pleat}" stroke-width="3.4"/>`
    + `<path d="M176 97q10-10 18-1q6 5 10-2" fill="none" stroke="${p.pleat}" stroke-width="4" stroke-linecap="round"/>`
    + `<ellipse cx="114" cy="238" rx="23" ry="14" fill="${u("blush")}"/><ellipse cx="266" cy="238" rx="23" ry="14" fill="${u("blush")}"/>`
    + eye(150, 206, face.eyes, id, { detail, k: 1.12 }) + eye(230, 206, face.eyes, id, { detail, k: 1.12 })
    + `<g transform="translate(0 8)">${mouth}</g>`;
  const arm = (cx: number) => `<ellipse cx="${cx}" cy="250" rx="17" ry="24" fill="${u("dough")}"/><path d="M${cx - 15} 258q3 15 15 15q12 0 15-15" fill="none" stroke="${p.pleat}" stroke-width="4" stroke-linecap="round"/>`;

  const basket = `<ellipse cx="190" cy="268" rx="118" ry="32" fill="${p.band}"/><ellipse cx="190" cy="274" rx="106" ry="20" fill="#3a2010" opacity=".55"/>`;
  const front = `<path d="M72 268C72 284 124 292 190 292C256 292 308 284 308 268V326C308 344 256 354 190 354C124 354 72 344 72 326Z" fill="${u("bamboo")}"/>`
    + `<path d="M72 268C72 284 124 292 190 292C256 292 308 284 308 268V326C308 344 256 354 190 354C124 354 72 344 72 326Z" fill="url(#form-${id})"/>`
    + `<path d="M75 272C80 285 128 294 190 294C252 294 300 285 305 272" fill="none" stroke="${p.steamer[0]}" stroke-width="7" stroke-linecap="round"/>`
    + `<path d="M72 290C100 306 280 306 308 290M72 328C100 344 280 344 308 328" fill="none" stroke="${p.band}" stroke-width="8" stroke-linecap="round"/>`
    + (detail ? `<path d="M110 300v30M150 304v32M190 305v33M230 304v32M270 300v30" stroke="${p.band}" stroke-width="2.4" opacity=".4"/>` : "");

  const body = part("cmp-body", basket
    + part("cmp-head", part("cmp-spin", bun + part("cmp-arm-l", arm(98), at.armL) + part("cmp-arm-r", arm(282), at.armR)), at.head)
    + front + steam);
  return defs + (shadow ? groundShadow(id, 190, 128) : "") + body + burst + (pose === "cheer" ? confetti(190, 180) : "");
}

const portraits = new Map<string, string>();

/** The round portrait as a data URL: the bun's face and pleats on the
 *  colour's ground, clipped to a disc. The textures are drawn at every size, as at the table. */
export function bunPortraitUrl(colour: BunColourId, small: boolean): string {
  const key = `${colour}/${small ? "s" : "l"}`;
  let url = portraits.get(key);
  if (!url) {
    url = dataUrl(bunPortraitSvg(colour));
    portraits.set(key, url);
  }
  return url;
}

export function bunPortraitSvg(colour: BunColourId): string {
  return portraitSvg(bunMarkup(colour, "p", { detail: true, shadow: false }), 190, 186, 128, colourOf(colour).disc);
}
