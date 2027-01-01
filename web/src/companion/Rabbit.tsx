// The Jade Rabbit, drawn in its 400-unit box on the store characters' rig:
// gradients only, no SVG filters. A Mid-Autumn moon rabbit: a crescent on
// its brow, a sprig of osmanthus tucked behind one ear, a ribbon at its
// neck and a mooncake pressed with a four-petal osmanthus. Its signature
// reaction is the mooncake share: it lifts the cake overhead, breaks it in
// two with a burst of crumbs, keeps one half at its chest and reaches the
// other toward the viewer.
import { RABBIT_COLOURS } from "./storePalette";
import type { RabbitColour, RabbitColourId } from "./storePalette";
import { ball, bits, confetti, dataUrl, eye, glow, groundShadow, part, portraitSvg, puff, ramp, sharedDefs } from "./rig";
import type { CharOpts, CharPose, EyeMode } from "./rig";

const colourOf = (c: RabbitColourId | RabbitColour): RabbitColour => (typeof c === "string" ? RABBIT_COLOURS[c] ?? RABBIT_COLOURS.moon : c);

/** Where the sleeping z rises from. */
export const RABBIT_Z: readonly [number, number] = [296, 96];

const FACE: Record<CharPose, { eyes: EyeMode; mouth: "smile" | "open" | "rest" }> = {
  idle: { eyes: "open", mouth: "smile" },
  hop: { eyes: "open", mouth: "smile" },
  cheer: { eyes: "happy", mouth: "open" },
  react: { eyes: "happy", mouth: "open" },
  sleep: { eyes: "sleep", mouth: "rest" },
};

const STILL: Partial<Record<CharPose, Record<string, string>>> = {
  hop: { body: "translate(0 -12)", earL: "rotate(-14 150 130)", earR: "rotate(14 222 130)", sprig: "rotate(-8 124 126)", bow: "rotate(6 248 240)" },
  cheer: { body: "translate(0 -34)", earL: "rotate(-16 150 130)", earR: "rotate(16 222 130)", prop: "translate(0 -8) rotate(-5 186 288)", sprig: "rotate(-12 124 126)", bow: "rotate(10 248 240)" },
  react: { head: "translate(-2 0) rotate(-6 186 240)", earL: "rotate(-14 150 130)", earR: "rotate(14 222 130)", halfL: "translate(-22 -4) rotate(-8 186 288)", halfR: "translate(54 18) translate(186 288) rotate(8) scale(1.55) translate(-186 -288)" },
  sleep: { head: "translate(0 10) rotate(5 186 240)", earL: "rotate(-30 150 130)", earR: "rotate(36 222 130)", prop: "translate(0 4) rotate(6 186 288)", sprig: "rotate(10 124 126)" },
};

/** One osmanthus floret: four round petals and a heart, `r` across its half. */
const floret = ([x, y]: [number, number], r: number, turn: number, [petal, heart]: RabbitColour["bloom"]): string =>
  `<g transform="translate(${x} ${y}) rotate(${turn})">` + [45, 135, 225, 315].map((a) => `<ellipse cx="0" cy="${-r * 0.56}" rx="${r * 0.44}" ry="${r * 0.6}" fill="${petal}" transform="rotate(${a})"/>`).join("")
  + `<circle r="${r * 0.28}" fill="${heart}"/></g>`;

export function rabbitMarkup(colour: RabbitColourId | RabbitColour, id: string, { pose = "idle", detail = true, shadow = true, still = false }: CharOpts = {}): string {
  const p = colourOf(colour);
  const face = FACE[pose];
  const at = (still || pose === "sleep" ? STILL[pose] : undefined) ?? {};
  const u = (name: string) => `url(#${name}-${id})`;

  const defs = `<defs>${sharedDefs(id)}${ball("fur", id, p.fur, [0.36, 0.28, 0.8])}${ball("cake", id, p.cake, [0.34, 0.28, 0.78])}`
    + ramp("ear", id, [p.fur[0], p.fur[1], p.fur[2]], [0, 0, 1, 1]) + ramp("earin", id, [p.earIn, p.earIn, p.blush], [0, 0, 0, 1]) + ramp("foot", id, p.foot, [0, 0, 0, 1])
    + ramp("ribbon", id, [p.ribbon[0], p.ribbon[1], p.ribbon[2]], [0, 0, 1, 1]) + ramp("leaf", id, p.leaf, [0, 0, 1, 1])
    + glow("under", id, "#3a2a4a", 0.28) + glow("blush", id, p.blush, 0.8, 0.25) + glow("ao", id, p.fur[3], 0.7)
    + (pose === "react" ? `<clipPath id="halfl-${id}"><rect x="126" y="230" width="60" height="116"/></clipPath><clipPath id="halfr-${id}"><rect x="186" y="230" width="60" height="116"/></clipPath>` : "")
    + `</defs>`;

  const foot = (cx: number) => `<ellipse cx="${cx}" cy="342" rx="34" ry="15" fill="${u("foot")}"/>`
    + (detail ? `<path d="M${cx - 10} 336v9M${cx + 4} 336v9" stroke="${p.foot[1]}" stroke-width="2.6" stroke-linecap="round" opacity=".7"/>` : "");
  const torso = part("cmp-tail", `<path d="${puff(262, 304, 21, 20, 6, 0.3)}" fill="${u("fur")}"/>`)
    + part("cmp-foot-l", foot(148)) + part("cmp-foot-r", foot(226))
    + `<ellipse cx="186" cy="282" rx="76" ry="70" fill="${u("fur")}"/>`
    + `<ellipse cx="186" cy="238" rx="70" ry="22" fill="${u("under")}"/>`
    // the chest ruff, which shows over the cake's top edge
    + `<path d="${puff(186, 246, 34, 11, 5, 0.2, 0.62)}" fill="${u("fur")}"/>`;

  const ear = (cx: number, s: number) => `<g transform="rotate(${-8 * s} ${cx} 120)"><ellipse cx="${cx}" cy="74" rx="24" ry="68" fill="${u("ear")}"/>`
    + `<ellipse cx="${cx}" cy="80" rx="10.5" ry="46" fill="${u("earin")}" opacity=".9"/>`
    + (detail ? `<path d="M${cx - 6 * s} 44q${-3 * s} 30 ${1 * s} 62" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" opacity=".45"/>` : "") + `</g>`;
  const look = { detail, ink: p.lid };
  const mouth = face.mouth === "open"
    ? `<path d="M174 211q12 5 24 0q-2 17-12 17q-10 0-12-17z" fill="#8a3038"/><path d="M179 222q7-4 14 0q-3 6-7 6q-4 0-7-6z" fill="#f08a8a"/>`
    : face.mouth === "rest" ? `<path d="M180 212q6 4 12 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`
      : `<path d="M186 205v7M174 213q6 7 12-1q6 8 12 1" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round" stroke-linejoin="round"/>`;
  // the sprig behind its left ear: two leaves and five florets, the same wherever it is drawn
  const sprig = `<path d="M126 128C104 122 90 104 90 84C110 90 124 106 126 128Z" fill="${u("leaf")}"/><path d="M124 130C102 136 82 128 70 112C92 104 112 110 124 130Z" fill="${u("leaf")}"/>`
    + (detail ? `<path d="M124 126Q106 110 94 90M122 130Q100 126 76 114" fill="none" stroke="${p.leaf[0]}" stroke-width="2" stroke-linecap="round" opacity=".7"/>` : "")
    + floret([112, 104], 10, 10, p.bloom) + floret([98, 122], 9, 40, p.bloom) + floret([120, 122], 9, -15, p.bloom)
    + (detail ? floret([102, 92], 7, 30, p.bloom) + floret([84, 108], 7, 0, p.bloom) : "");
  const head = part("cmp-ear-l", ear(148, 1), at.earL) + part("cmp-ear-r", ear(224, -1), at.earR)
    + `<ellipse cx="186" cy="172" rx="88" ry="76" fill="${u("fur")}"/>`
    // cheek tufts, and the crescent on its brow
    + (detail ? `<path d="M101 196l-10 3l8 4l-6 6l12-2zM271 196l10 3l-8 4l6 6l-12-2z" fill="${p.fur[1]}"/>` : "")
    + `<path transform="rotate(-24 186 118)" d="M173 112A13 13 0 0 0 199 112A17 17 0 0 1 173 112Z" fill="${p.moon}"/>`
    + `<ellipse cx="123" cy="201" rx="21" ry="13.5" fill="${u("blush")}"/><ellipse cx="249" cy="201" rx="21" ry="13.5" fill="${u("blush")}"/>`
    + eye(152, 174, face.eyes, id, look) + eye(220, 174, face.eyes, id, look)
    + `<path d="M177 195Q186 190 195 195Q193 204 186 205Q179 204 177 195Z" fill="${p.nose}"/><ellipse cx="183" cy="195.5" rx="3.4" ry="1.6" fill="#fff" opacity=".5"/>`
    + mouth
    + part("cmp-sprig", sprig, at.sprig);

  // the ribbon at its neck, tied in a bow at its right shoulder
  const bow = part("cmp-bow", `<path d="M244 244L230 272L243 267L249 246Z" fill="${p.ribbon[2]}"/><path d="M252 244L268 270L255 266L247 246Z" fill="${u("ribbon")}"/>`
    + `<path d="M248 240C232 222 216 228 218 242C220 254 238 250 248 240Z" fill="${u("ribbon")}"/><path d="M248 240C264 222 280 228 278 242C276 254 258 250 248 240Z" fill="${u("ribbon")}"/>`
    + (detail ? `<path d="M232 268l10-3.6M256 263l10 3.6" stroke="${p.trim}" stroke-width="2.6" stroke-linecap="round"/><path d="M226 240q8-8 16-2M270 240q-8-8-16-2" fill="none" stroke="${p.ribbon[3]}" stroke-width="2" stroke-linecap="round" opacity=".5"/>` : "")
    + `<circle cx="248" cy="241" r="6.5" fill="${p.ribbon[1]}"/><ellipse cx="246" cy="239" rx="2.4" ry="1.5" fill="#fff" opacity=".6"/>`, at.bow);

  // the pressed osmanthus: four petals and a beaded rim
  const petals = [0, 1, 2, 3].map((i) => `<path transform="rotate(${45 + i * 90} 186 288)" d="M186 283q-12-13 0-26q12 13 0 26"/>`).join("");
  const beads = Array.from({ length: 12 }, (_, i) => { const a = (i * Math.PI) / 6; return `<circle cx="${Math.round(186 + 34 * Math.cos(a))}" cy="${Math.round(288 + 34 * Math.sin(a))}" r="2.2"/>`; }).join("");
  const cake = `<path d="${puff(186, 288, 47, 47, 12, 0.2, 0.56)}" fill="${u("cake")}"/>`
    + `<circle cx="186" cy="288" r="29" fill="none" stroke="${p.cakeLine}" stroke-width="2.6" opacity=".7"/>`
    + (detail ? `<g fill="none" stroke="${p.cakeLine}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" opacity=".8">${petals}</g><g fill="${p.cakeLine}" opacity=".55">${beads}</g>` : "")
    + `<circle cx="186" cy="288" r="5" fill="${p.cakeLine}" opacity=".8"/>`
    + (detail ? `<path d="M156 260q14-12 30-12" stroke="${p.cake[0]}" stroke-width="4" fill="none" stroke-linecap="round" opacity=".7"/>` : "");
  const paw = (cx: number, s: number) => `<ellipse cx="${cx}" cy="292" rx="17" ry="21" fill="${u("fur")}" transform="rotate(${20 * s} ${cx} 288)"/>`
    + (detail ? `<path d="M${cx - 4} 280v8M${cx + 4} 280v8" stroke="${p.fur[2]}" stroke-width="2.2" stroke-linecap="round" opacity=".7" transform="rotate(${20 * s} ${cx} 288)"/>` : "");
  const pawL = paw(140, 1), pawR = paw(232, -1);
  const whole = part("cmp-prop", cake + pawL + pawR, at.prop);
  const reach = part("cmp-reach", `<path d="M236 266L296 304" stroke="${p.fur[2]}" stroke-width="40" stroke-linecap="round"/><path d="M236 266L296 304" stroke="${p.fur[1]}" stroke-width="33" stroke-linecap="round"/>`);
  const halves = part("cmp-half-l", `<g clip-path="url(#halfl-${id})">${cake}</g>` + pawL, at.halfL) + reach
    + part("cmp-half-r", `<g clip-path="url(#halfr-${id})">${cake}</g><path d="M186 244v88" stroke="${p.cake[0]}" stroke-width="5" opacity=".8"/>` + pawR, at.halfR)
    + (still ? "" : bits("cmp-crumbs", 186, 96, 46, 7, [p.cake[1], p.bloom[0], p.cake[2]], -200, 20, 0.7));

  const body = part("cmp-body", part("cmp-torso", torso) + bow + part("cmp-head", head, at.head) + (pose === "react" ? halves : whole), at.body);
  return defs + (shadow ? groundShadow(id, 188, 112) : "") + body + (pose === "cheer" ? confetti(186, 150) : "");
}

const portraits = new Map<string, string>();

export function rabbitPortraitUrl(colour: RabbitColourId, small: boolean): string {
  const key = `${colour}/${small ? "s" : "l"}`;
  let url = portraits.get(key);
  if (!url) {
    url = dataUrl(rabbitPortraitSvg(colour));
    portraits.set(key, url);
  }
  return url;
}

export function rabbitPortraitSvg(colour: RabbitColourId): string {
  return portraitSvg(rabbitMarkup(colour, "p", { detail: true, shadow: false }), 186, 138, 136, colourOf(colour).disc);
}
