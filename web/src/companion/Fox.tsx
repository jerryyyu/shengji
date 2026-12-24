// The Spirit Fox, drawn in its 400-unit box on the store characters' rig:
// gradients only, no SVG filters. An autumn spirit fox: a flower mark on its
// brow, cheek ruffs, a neckerchief, a red maple leaf held by its stem, and
// one small foxfire that keeps by the tip of its tail. Its tail is behind it
// (the box's left), as the Lamb's, the Cat's and the Lion's are. Its
// signature reaction is the foxfire dance: it tosses the leaf up, the leaf
// spins over its head and lights two foxfires beside it while the tail's own flares; they bob, then
// scatter with a glint as the leaf drifts back down to its paw.
import { FOX_COLOURS } from "./storePalette";
import type { FoxColour, FoxColourId } from "./storePalette";
import { ball, confetti, spark, dataUrl, edge, eye, glow, groundShadow, part, portraitSvg, ramp, sharedDefs } from "./rig";
import type { CharOpts, CharPose, EyeMode } from "./rig";

const colourOf = (c: FoxColourId | FoxColour): FoxColour => (typeof c === "string" ? FOX_COLOURS[c] ?? FOX_COLOURS.orange : c);

/** Where the sleeping z rises from. */
export const FOX_Z: readonly [number, number] = [318, 96];

const FACE: Record<CharPose, { eyes: EyeMode; mouth: "smile" | "open" | "rest" }> = {
  idle: { eyes: "open", mouth: "smile" },
  hop: { eyes: "open", mouth: "smile" },
  cheer: { eyes: "happy", mouth: "open" },
  react: { eyes: "open", mouth: "open" },
  sleep: { eyes: "sleep", mouth: "rest" },
};

/** The maple leaf in a unit box round its middle, tip up: five points, the
 *  edge curving in between them. `flairLayer.ts` draws the trail's leaf from the same numbers. */
export const MAPLE_TIPS: readonly (readonly [number, number])[] = [[0, -1], [0.78, -0.64], [0.98, 0.12], [0.5, 0.62], [0.07, 0.4]];
export const MAPLE_DIPS: readonly (readonly [number, number])[] = [[0.2, -0.34], [0.4, -0.1], [0.42, 0.3], [0.2, 0.34]];
const maplePath = (): string => {
  const pt = (q: readonly [number, number], s: number) => `${s * q[0]} ${q[1]}`;
  let d = `M${pt(MAPLE_TIPS[0], 1)}`;
  for (let i = 0; i < 4; i++) d += `Q${pt(MAPLE_DIPS[i], 1)} ${pt(MAPLE_TIPS[i + 1], 1)}`;
  d += `L${pt(MAPLE_TIPS[4], -1)}`;
  for (let i = 3; i >= 0; i--) d += `Q${pt(MAPLE_DIPS[i], -1)} ${pt(MAPLE_TIPS[i], -1)}`;
  return d + "Z";
};

/** One foxfire, `s` times its 44-unit height, its foot at (x, y). */
const wisp = (x: number, y: number, s: number, f: readonly [string, string, string]): string =>
  `<g transform="translate(${x} ${y}) scale(${s})"><path d="M0 -44C4 -30 16 -24 16 -10C16 0 8 6 0 6C-8 6 -16 0 -16 -10C-16 -18 -10 -22 -8 -30C-4 -26 -2 -34 0 -44Z" fill="${f[2]}"/>`
  + `<path d="M0 -30C3 -22 10 -17 10 -9C10 -2 5 2 0 2C-5 2 -10 -2 -10 -9C-10 -13 -6 -16 -5 -20C-3 -18 -1 -24 0 -30Z" fill="${f[1]}"/><ellipse cx="0" cy="-7" rx="4.6" ry="5.6" fill="${f[0]}"/></g>`;

const STILL: Partial<Record<CharPose, Record<string, string>>> = {
  hop: { body: "translate(0 -12)", tail: "rotate(10 128 322)", earL: "rotate(-8 140 112)", earR: "rotate(8 232 112)", prop: "rotate(-6 252 302)" },
  cheer: { body: "translate(0 -34)", head: "rotate(-6 186 238)", tail: "rotate(14 128 322)", prop: "translate(0 -10) rotate(-14 252 302)" },
  react: { head: "translate(0 -8) rotate(-6 186 238)", tail: "rotate(16 128 322)", toss: "translate(-104 -196) translate(290 232) rotate(-12) translate(-290 -232)", fire: "translate(46 162) scale(1.5) translate(-46 -162)",
           earL: "rotate(-8 140 112)", earR: "rotate(8 232 112)" },
  sleep: { head: "translate(0 12) rotate(6 186 238)", earL: "rotate(-14 140 112)", earR: "rotate(14 232 112)", tail: "rotate(-8 128 322)", prop: "rotate(24 252 302)" },
};

export function foxMarkup(colour: FoxColourId | FoxColour, id: string, { pose = "idle", detail = true, shadow = true, still = false }: CharOpts = {}): string {
  const p = colourOf(colour);
  const face = FACE[pose];
  const at = (still || pose === "sleep" ? STILL[pose] : undefined) ?? {};
  const u = (name: string) => `url(#${name}-${id})`;

  const defs = `<defs>${sharedDefs(id)}${ball("fur", id, p.fur, [0.36, 0.28, 0.8])}`
    + ramp("tail", id, [p.fur[0], p.fur[1], p.fur[2]], [0, 0, 1, 1]) + ramp("scarf", id, [p.scarf[0], p.scarf[1], p.scarf[2]], [0, 0, 1, 1])
    + ramp("leaf", id, p.leaf, [0, 0, 1, 1]) + ramp("sock", id, [p.fur[1], p.fur[2], p.dark], [0, 0, 0, 1])
    + glow("under", id, "#3a1a10", 0.32) + glow("blush", id, p.blush, 0.75, 0.25) + glow("halo", id, p.fire[1], 0.5)
    + `</defs>`;

  // the tail, behind it, its tip's fur in a ragged line, and the foxfire that keeps by it (asleep, the fire is out)
  const fire = pose === "sleep" ? "" : part("cmp-fire", `<circle cx="46" cy="148" r="26" fill="${u("halo")}"/>` + wisp(46, 162, 0.72, p.fire), at.fire);
  const torso = part("cmp-tail", `<path d="M140 338C50 348 0 270 30 200C40 176 70 174 80 196C62 238 82 272 136 288Z" fill="${u("tail")}"/>`
      + `<path d="M26 212C34 178 68 170 80 196C75 201 70 208 66 216L59 209L57 226L48 219L47 238C37 232 30 223 26 212Z" fill="${p.tip}"/>`
      + (detail ? `<path d="M60 300q24 14 56 12M44 268q10 22 30 34" fill="none" stroke="${p.fur[3]}" stroke-width="2.6" stroke-linecap="round" opacity=".3"/>` : ""), at.tail)
    + fire
    + `<ellipse cx="150" cy="344" rx="28" ry="13" fill="${p.dark}"/><ellipse cx="222" cy="344" rx="28" ry="13" fill="${p.dark}"/>`
    + `<ellipse cx="186" cy="284" rx="70" ry="70" fill="${u("fur")}"/>`
    + `<path d="M150 292C150 268 166 256 186 256C206 256 222 268 222 292C222 322 208 340 186 340C164 340 150 322 150 292Z" fill="${p.cream}"/>`
    + `<ellipse cx="186" cy="244" rx="68" ry="22" fill="${u("under")}"/>`;

  // its neckerchief is its colourway's own: a band and the point that hangs from it
  const scarf = `<path d="M148 254Q186 274 224 254L186 310Z" fill="${u("scarf")}"/>`
    + `<path d="M118 226Q186 264 254 226L258 248Q186 288 114 248Z" fill="${u("scarf")}"/>`
    + `<path d="M124 231Q186 266 248 231L254 226Q186 264 118 226Z" fill="${p.scarf[3]}" opacity=".5"/>`
    + (detail ? `<path d="M116 243Q186 282 256 243" fill="none" stroke="${p.trim}" stroke-width="2.6"/><path d="M157 262L186 302L215 262" fill="none" stroke="${p.trim}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>` : "");

  const ear = (s: number) => {
    const x = (v: number) => 186 + s * v;
    return `<path d="M${x(-84)} 132Q${x(-92)} 60 ${x(-76)} 28Q${x(-70)} 18 ${x(-60)} 26Q${x(-24)} 54 ${x(-6)} 90Z" fill="${u("tail")}"/>`
      + `<path d="M${x(-88)} 78Q${x(-86)} 44 ${x(-76)} 28Q${x(-70)} 18 ${x(-60)} 26Q${x(-48)} 35 ${x(-38)} 46Q${x(-62)} 52 ${x(-88)} 78Z" fill="${p.dark}"/>`
      + `<path d="M${x(-70)} 108Q${x(-76)} 66 ${x(-68)} 46Q${x(-44)} 62 ${x(-30)} 88Z" fill="${p.earIn}"/>`
      + (detail ? `<path d="M${x(-62)} 104l${s * 4}-16M${x(-52)} 98l${s * 3}-13" stroke="${p.cream}" stroke-width="2.6" stroke-linecap="round" opacity=".8"/>` : "");
  };
  const ruff = (s: number) => {
    const x = (v: number) => 186 + s * v;
    return `<path d="M${x(-96)} 168L${x(-124)} 180L${x(-102)} 188L${x(-120)} 206L${x(-92)} 206Z" fill="${p.cream}"/>`;
  };
  const look = { detail, ink: p.lid, fill: p.eye ?? "", pupil: p.pupil ?? "" };
  const mouth = face.mouth === "open"
    ? `<path d="M175 216q11 5 22 0q-2 15-11 15q-9 0-11-15z" fill="#8a3038"/><path d="M180 226q6-4 12 0q-3 5-6 5q-3 0-6-5z" fill="#f08a8a"/>`
    : face.mouth === "rest" ? `<path d="M180 218q6 4 12 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`
      : `<path d="M186 211v6M173 218q7 8 13-1q6 9 13 1" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round" stroke-linejoin="round"/>`;
  const head = part("cmp-ear-l", ear(1), at.earL) + part("cmp-ear-r", ear(-1), at.earR)
    + ruff(1) + ruff(-1)
    + `<path d="M82 154C82 102 132 74 186 74C240 74 290 102 290 154C290 196 254 228 186 240C118 228 82 196 82 154Z" fill="${u("fur")}"/>` + edge("M82 154C82 102 132 74 186 74C240 74 290 102 290 154C290 196 254 228 186 240C118 228 82 196 82 154Z", id, 4)
    + `<path d="M86 176C124 160 158 192 186 200C214 192 248 160 286 176C274 212 238 230 186 239C134 230 98 212 86 176Z" fill="${p.cream}"/>`
    // the flower mark on its brow: a flame petal and two leaves
    + `<path d="M186 94C193 105 193 116 186 124C179 116 179 105 186 94Z" fill="${p.mark}"/>`
    + (detail ? `<path d="M175 110C180 112 182 117 181 123C176 121 173 116 175 110ZM197 110C192 112 190 117 191 123C196 121 199 116 197 110Z" fill="${p.mark}"/>` : "")
    + `<ellipse cx="118" cy="198" rx="19" ry="12" fill="${u("blush")}"/><ellipse cx="254" cy="198" rx="19" ry="12" fill="${u("blush")}"/>`
    + eye(146, 156, face.eyes, id, look) + eye(226, 156, face.eyes, id, look)
    + (detail && face.eyes === "open" ? `<path d="M126 144q-8-2-13-8M246 144q8-2 13-8" fill="none" stroke="${p.lid}" stroke-width="3.4" stroke-linecap="round" opacity=".8"/>` : "")
    + `<ellipse cx="186" cy="203" rx="11.5" ry="8.5" fill="${p.nose}"/><ellipse cx="183" cy="200" rx="3.6" ry="1.8" fill="#fff" opacity=".55"/>`
    + mouth;

  // the maple leaf, held by its stem in the right paw; in the special it is the leaf alone that flies (`cmp-toss`)
  const leaf = `<g transform="translate(290 232) rotate(20) scale(46)"><path d="M0 0.3L0 1.62" stroke="${p.leaf[2]}" stroke-width=".09" stroke-linecap="round"/>`
    + `<path d="${maplePath()}" fill="${u("leaf")}"/>`
    + (detail ? `<path d="M0 0.4L0 -0.78M0 0.3L0.6 -0.5M0 0.3L-0.6 -0.5M0 0.34L0.76 0.12M0 0.34L-0.76 0.12M0 0.38L0.4 0.52M0 0.38L-0.4 0.52" fill="none" stroke="${p.vein}" stroke-width=".05" stroke-linecap="round" opacity=".85"/>` : "")
    + `</g>`;
  const sock = (cx: number, s: number) => `<ellipse cx="${cx}" cy="304" rx="17" ry="23" fill="${u("sock")}" transform="rotate(${16 * s} ${cx} 304)"/>`;
  const prop = part("cmp-prop", part("cmp-toss", leaf, at.toss) + sock(252, -1), at.prop);

  // the two foxfires the leaf lights to join the tail's, drawn where each hangs by the leaf; their keyframes bring them in and send them off
  const lit = pose === "react" ? part("cmp-wisp cmp-wisp1", wisp(96, 46, 0.9, p.fire)) + part("cmp-wisp cmp-wisp2", wisp(280, 38, 0.9, p.fire))
    + (still ? "" : `<g class="cmp-glint">${spark(96, 22, 2.2, p.fire[0])}${spark(280, 14, 2, p.fire[0])}${spark(46, 136, 1.8, p.fire[0])}</g>`) : "";
  const body = part("cmp-body", part("cmp-torso", torso) + scarf + sock(140, 1) + part("cmp-head", head, at.head) + prop + lit, at.body);
  return defs + (shadow ? groundShadow(id, 176, 126) : "") + body + (pose === "cheer" ? confetti(186, 150) : "");
}

const portraits = new Map<string, string>();

export function foxPortraitUrl(colour: FoxColourId, small: boolean): string {
  const key = `${colour}/${small ? "s" : "l"}`;
  let url = portraits.get(key);
  if (!url) {
    url = dataUrl(foxPortraitSvg(colour));
    portraits.set(key, url);
  }
  return url;
}

export function foxPortraitSvg(colour: FoxColourId): string {
  return portraitSvg(foxMarkup(colour, "p", { detail: true, shadow: false }), 186, 138, 132, colourOf(colour).disc);
}
