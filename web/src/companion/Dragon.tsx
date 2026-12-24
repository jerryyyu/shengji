// The Little Dragon, drawn in its 400-unit box on the store characters'
// rig: gradients only, no SVG filters. A New Year dragon with
// antlers, a crest and cheek mane, long curling whiskers,
// scales, fins down its tail to a flame at the tip, and a pearl in its
// paws. Its signature reaction is the pearl chase: a cloud gathers under
// it and lifts it, it tosses the pearl ahead and turns one loop after it,
// rears, and touches the pearl, which flares red and gold; then it lands.
import { DRAGON_COLOURS } from "./storePalette";
import type { DragonColour, DragonColourId } from "./storePalette";
import { bits, confetti, curl, dataUrl, eye, glow, groundShadow, part, plainBall, portraitSvg, puff, ramp, sharedDefs, spark } from "./rig";
import type { CharOpts, CharPose, EyeMode } from "./rig";

const colourOf = (c: DragonColourId | DragonColour): DragonColour => (typeof c === "string" ? DRAGON_COLOURS[c] ?? DRAGON_COLOURS.red : c);

/** Where the sleeping z rises from. */
export const DRAGON_Z: readonly [number, number] = [322, 80];

const FACE: Record<CharPose, { eyes: EyeMode; mouth: "smile" | "open" | "rest" }> = {
  idle: { eyes: "open", mouth: "smile" },
  hop: { eyes: "open", mouth: "smile" },
  cheer: { eyes: "happy", mouth: "open" },
  react: { eyes: "happy", mouth: "open" },
  sleep: { eyes: "sleep", mouth: "rest" },
};

const STILL: Partial<Record<CharPose, Record<string, string>>> = {
  hop: { body: "translate(0 -12)", prop: "translate(0 -6)", tail: "rotate(-10 130 320)", earL: "rotate(6 106 146)", earR: "rotate(-6 274 146)" },
  cheer: { body: "translate(0 -34)", head: "rotate(-6 190 226)", prop: "translate(0 -10)", tail: "rotate(-16 130 320)", earL: "rotate(10 106 146)", earR: "rotate(-10 274 146)" },
  react: { body: "translate(0 -62)", head: "translate(4 4) rotate(5 190 226)", tail: "rotate(18 130 320)", prop: "translate(116 -112) translate(190 292) scale(1.25) translate(-190 -292)",
           armR: "rotate(-58 236 276)", armL: "rotate(-20 144 276)" },
  sleep: { head: "translate(0 14) rotate(6 190 226)", prop: "translate(0 4)", earL: "rotate(-8 106 146)", earR: "rotate(8 274 146)" },
};

export function dragonMarkup(colour: DragonColourId | DragonColour, id: string, { pose = "idle", detail = true, shadow = true, still = false }: CharOpts = {}): string {
  const p = colourOf(colour);
  const face = FACE[pose];
  const at = (still || pose === "sleep" ? STILL[pose] : undefined) ?? {};
  const u = (name: string) => `url(#${name}-${id})`;

  const defs = `<defs>${sharedDefs(id)}${plainBall("body", id, p.body, [0.36, 0.26, 0.82])}${plainBall("horn", id, p.horn, [0.34, 0.28, 0.85])}${plainBall("mane", id, p.mane, [0.36, 0.28, 0.8])}`
    + plainBall("pearl", id, p.pearl, [0.34, 0.28, 0.8]) + ramp("limb", id, [p.body[0], p.body[1], p.body[2]], [0, 0, 1, 1]) + ramp("cloud", id, p.cloud, [0, 0, 0, 1])
    + glow("under", id, "#2a0a14", 0.35) + glow("blush", id, p.blush, 0.8, 0.25) + glow("sheen", id, p.pearl[0], 0.55)
    + `</defs>`;

  // the tail, behind it: three fins down its back to a flame at the tip
  const fin = (x: number, y: number, r: number) => `<path transform="translate(${x} ${y}) rotate(${r})" d="M-11 2Q-2 -20 11 2Z" fill="${u("horn")}"/>`;
  const torso = part("cmp-tail", fin(112, 336, 196) + fin(82, 318, 232) + fin(62, 290, 262)
      + `<path d="M140 324C94 326 62 294 70 252" fill="none" stroke="${u("limb")}" stroke-width="28" stroke-linecap="round"/>`
      + (detail ? `<path d="M118 316q-8 6-18 4M96 306q-10 2-18-4M82 288q-10-2-14-10" fill="none" stroke="${p.scale}" stroke-width="2.6" stroke-linecap="round" opacity="${p.scaleOpacity}"/>` : "")
      + `<path d="M70 262C46 250 36 226 44 200C50 212 56 214 58 204C60 190 66 180 76 172C74 188 82 196 88 206C96 222 96 250 70 262Z" fill="${u("horn")}"/>`
      + `<path d="M70 250C58 242 54 228 58 216C64 224 68 220 70 210C76 222 82 236 70 250Z" fill="${p.horn[0]}" opacity=".8"/>`, at.tail)
    + `<ellipse cx="158" cy="342" rx="27" ry="13" fill="${p.body[2]}"/><ellipse cx="222" cy="342" rx="27" ry="13" fill="${p.body[2]}"/>`
    + (detail ? `<path d="M146 338v8M158 338v8M210 338v8M222 338v8" stroke="${p.horn[1]}" stroke-width="2.6" stroke-linecap="round" opacity=".85"/>` : "")
    + `<ellipse cx="190" cy="278" rx="64" ry="62" fill="${u("body")}"/>`
    // scales in rows on its flanks, belly plates down its front
    + (detail ? `<g fill="none" stroke="${p.scale}" stroke-width="2.6" stroke-linecap="round" opacity="${p.scaleOpacity}"><path d="M134 262q7 8 14 0M132 282q7 8 14 0M138 302q7 8 14 0M232 262q7 8 14 0M234 282q7 8 14 0M228 302q7 8 14 0"/></g>` : "")
    + `<ellipse cx="190" cy="288" rx="38" ry="42" fill="${p.belly}"/>`
    + (detail ? `<path d="M160 304q30 10 60 0M166 320q24 8 48 0" fill="none" stroke="${p.body[2]}" stroke-width="2.6" stroke-linecap="round" opacity=".35"/>` : "")
    + `<ellipse cx="190" cy="240" rx="68" ry="20" fill="${u("under")}"/>`;

  // the pearl, with three small flames licking up from it, and the paws that hold it
  const lick = (x: number, y: number, r: number, s: number) => `<g transform="translate(${x} ${y}) rotate(${r}) scale(${s})"><path d="M0 0C-9 -8 -8 -20 0 -30C2 -22 9 -18 8 -8C8 -3 4 0 0 0Z" fill="${p.flame[1]}"/><path d="M0 -2C-5 -7 -4 -14 0 -20C1 -15 5 -12 4 -7C4 -4 2 -2 0 -2Z" fill="${p.flame[0]}"/></g>`;
  const pearl = lick(190, 270, 0, 1) + lick(170, 276, -38, 0.8) + lick(210, 276, 38, 0.8)
    + `<circle cx="190" cy="292" r="25" fill="${u("pearl")}"/>`
    + `<ellipse cx="181" cy="281" rx="7.5" ry="4.6" fill="#fff" opacity=".85" transform="rotate(-30 181 281)"/><circle cx="200" cy="303" r="3" fill="#fff" opacity=".5"/>`;
  const arm = (cx: number, s: number) => `<ellipse cx="${cx}" cy="292" rx="15" ry="20" fill="${u("limb")}" transform="rotate(${22 * s} ${cx} 292)"/>`
    + (detail ? `<path d="M${cx - 4 * s} 300l${3 * s} 7M${cx + 3 * s} 302l${2 * s} 7" stroke="${p.horn[1]}" stroke-width="2.4" stroke-linecap="round" opacity=".85"/>` : "");

  const horn = (s: number) => {
    const x = (v: number) => 190 + s * v;
    return `<path d="M${x(-40)} 92C${x(-56)} 66 ${x(-52)} 40 ${x(-36)} 30C${x(-36)} 50 ${x(-26)} 62 ${x(-16)} 80Z" fill="${u("horn")}"/>`
      + `<path d="M${x(-50)} 62C${x(-66)} 58 ${x(-74)} 44 ${x(-70)} 32C${x(-60)} 42 ${x(-52)} 46 ${x(-42)} 52Z" fill="${u("horn")}"/>`
      + (detail ? `<path d="M${x(-40)} 80Q${x(-46)} 60 ${x(-38)} 42" fill="none" stroke="${p.horn[0]}" stroke-width="2.6" stroke-linecap="round" opacity=".8"/>` : "");
  };
  // the cheek mane: three flame locks a side, where a drake would have a fin
  const lock = (s: number) => {
    const x = (v: number) => 190 + s * v;
    return `<path d="M${x(-86)} 116C${x(-112)} 106 ${x(-128)} 114 ${x(-136)} 130C${x(-124)} 128 ${x(-116)} 132 ${x(-112)} 138C${x(-128)} 142 ${x(-138)} 154 ${x(-138)} 170C${x(-126)} 164 ${x(-116)} 166 ${x(-108)} 172C${x(-118)} 180 ${x(-120)} 192 ${x(-116)} 204C${x(-104)} 194 ${x(-92)} 190 ${x(-80)} 190Z" fill="${u("mane")}"/>`;
  };
  const brow = (s: number) => {
    const x = (v: number) => 190 + s * v;
    return `<path d="M${x(-66)} 120Q${x(-50)} 106 ${x(-24)} 114Q${x(-42)} 114 ${x(-50)} 123Q${x(-58)} 119 ${x(-66)} 120Z" fill="${p.horn[1]}"/>`;
  };
  const whisker = (s: number) => {
    const x = (v: number) => 190 + s * v;
    return `<path d="M${x(-44)} 186C${x(-70)} 190 ${x(-96)} 178 ${x(-108)} 196C${x(-116)} 210 ${x(-104)} 222 ${x(-94)} 214" fill="none" stroke="${p.whisker}" stroke-width="5" stroke-linecap="round"/>`;
  };
  const mouth = face.mouth === "open"
    ? `<path d="M177 200q13 6 26 0q-2 17-13 17q-11 0-13-17z" fill="#7a1a26"/><path d="M183 211q7-4 14 0q-3 6-7 6q-4 0-7-6z" fill="#f08a8a"/>`
    : face.mouth === "rest" ? `<path d="M183 203q7 5 14 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`
      : `<path d="M172 200q18 12 36 0" fill="none" stroke="#7a4030" stroke-width="5.2" stroke-linecap="round"/>`
        + (detail ? `<path d="M176 203l3 6l3-5M198 204l3 5l3-6" fill="#fff" />` : "");
  const big = { k: 1.12, detail, glint: 5.4 };
  const head = horn(1) + horn(-1)
    + part("cmp-ear-l", lock(1), at.earL) + part("cmp-ear-r", lock(-1), at.earR)
    + `<path d="M96 148C96 100 138 72 190 72C242 72 284 100 284 148C284 194 246 226 190 226C134 226 96 194 96 148Z" fill="${u("body")}"/>`
    // the crest between its antlers, with a scroll on it
    + `<path d="${puff(190, 80, 34, 14, 6, 0.3, 0.62)}" fill="${u("mane")}"/>`
    + (detail ? `<g fill="none" stroke="${p.horn[1]}" stroke-width="3" stroke-linecap="round" opacity=".8">${curl(176, 84, -10, 0.6)}</g>` : "")
    + `<ellipse cx="150" cy="152" rx="25" ry="27" fill="${p.belly}"/><ellipse cx="230" cy="152" rx="25" ry="27" fill="${p.belly}"/>`
    + brow(1) + brow(-1)
    // the muzzle: broad, with the two nose bumps of a long
    + `<path d="M140 194C140 176 156 168 172 174C178 166 202 166 208 174C224 168 240 176 240 194C240 210 218 220 190 220C162 220 140 210 140 194Z" fill="${p.belly}"/>`
    + `<ellipse cx="116" cy="190" rx="17" ry="11" fill="${u("blush")}"/><ellipse cx="264" cy="190" rx="17" ry="11" fill="${u("blush")}"/>`
    + eye(150, 152, face.eyes, id, big) + eye(230, 152, face.eyes, id, big)
    + `<ellipse cx="178" cy="183" rx="4" ry="3" fill="${p.body[3]}"/><ellipse cx="202" cy="183" rx="4" ry="3" fill="${p.body[3]}"/>`
    + mouth
    + whisker(1) + whisker(-1);

  // The special's own: the cloud that lifts it, and the flare where it touches the pearl.
  const flying = pose === "react";
  const cloud = flying ? part("cmp-cloud", `<path d="${puff(190, 356, 96, 20, 9, 0.2, 0.6)}" fill="${u("cloud")}"/>`
    + `<g fill="none" stroke="${p.cloudInk}" stroke-width="3.4" stroke-linecap="round">${curl(120, 358, 0, 0.9)}${curl(232, 360, 0, 0.9)}${curl(178, 352, -10, 0.7)}</g>`) : "";
  const flare = flying && !still ? `<g class="cmp-flare"><circle cx="306" cy="180" r="52" fill="${u("sheen")}"/>` + bits("cmp-flare-bits", 306, 180, 62, 8, [p.flame[0], p.flame[1], "#fff6e6"], 0, 315, 0.9) + `</g>` : "";
  const puffs = pose === "cheer" ? `<g class="cmp-puffs">${spark(232, 222, 1.5, p.flame[0])}${spark(256, 200, 1, "#fff6e6")}${spark(250, 240, 0.8, p.flame[1])}</g>` : "";

  // the paws hold the pearl at rest; in the special the pearl flies alone (`cmp-prop`) and the near paw reaches after it
  const figure = part("cmp-spin", part("cmp-torso", torso) + part("cmp-arm-l", arm(144, 1), at.armL) + part("cmp-head", head, at.head) + (flying ? part("cmp-arm-r", arm(236, -1), at.armR) : ""));
  const held = part("cmp-prop", pearl, at.prop) + (flying ? "" : part("cmp-arm-r", arm(236, -1), at.armR));
  const body = part("cmp-body", cloud + figure + flare + held, at.body);
  return defs + (shadow ? groundShadow(id, 180, 126) : "") + body + puffs + (pose === "cheer" ? confetti(190, 150) : "");
}

const portraits = new Map<string, string>();

export function dragonPortraitUrl(colour: DragonColourId, small: boolean): string {
  const key = `${colour}/${small ? "s" : "l"}`;
  let url = portraits.get(key);
  if (!url) {
    url = dataUrl(dragonPortraitSvg(colour));
    portraits.set(key, url);
  }
  return url;
}

export function dragonPortraitSvg(colour: DragonColourId): string {
  return portraitSvg(dragonMarkup(colour, "p", { detail: true, shadow: false }), 190, 136, 134, colourOf(colour).disc);
}
