// A small board only the tests draw, with one of every part a board has: still art at
// the centre, in a corner and across the zone; a lamp that toggles and
// lights a part in the centre; and a bell that swings once and sets the lamp off.
import { svg } from "../drawing";
import { WINDOW_R } from "../slots";
import type { BoardArt, Box, Part } from "../types";

const LAMP: Box = [0, 0, 52, 52];
const BELL: Box = [0, 0, 40, 44];
const DISC: Box = [-97, -97, 194, 194];
const MARK: Box = [6, 6, 38, 38];
const PROP: Box = [-24, -24, 48, 48];
const prop = svg(PROP, `<circle r="${WINDOW_R}" fill="#8a1a22"/>`);
const ZONE: Box = [0, 0, 518, 218];

const lit: Part = { id: "lit", box: LAMP, src: svg(LAMP, `<circle cx="26" cy="24" r="14" fill="#ffd9a0"/>`) };
const glow: Part = { id: "glow", at: "centre", box: DISC, src: svg(DISC, `<circle r="90" fill="#b42a12"/>`) };

const art: BoardArt = {
  still: [
    { at: "zone", box: ZONE, src: svg(ZONE, `<circle cx="60" cy="40" r="2" fill="#b24734"/><circle cx="458" cy="178" r="2" fill="#b24734"/>`) },
    { at: "centre", box: DISC, src: svg(DISC, `<circle r="97" fill="#590d15"/>`) },
    { at: "tl", box: MARK, src: svg(MARK, `<path d="M6 44V6H44" fill="none" stroke="#ba5a39"/>`) },
    { at: "window-tl", box: PROP, src: prop }, { at: "window-tr", box: PROP, src: prop },
    { at: "window-bl", box: PROP, src: prop }, { at: "window-br", box: PROP, src: prop },
  ],
  widgets: [{
    slot: "R", names: { en: "Lamp", zh: "灯", hant: "燈" },
    still: svg(LAMP, `<rect x="20" y="36" width="12" height="12" fill="#341216"/><circle cx="26" cy="24" r="14" fill="#8a1a22"/>`),
    parts: [glow, lit],
    start: "off",
    states: {
      off: { pose: { lit: { opacity: 0 }, glow: { opacity: 0 } }, on: { tap: { act: "light", to: "lit" }, won: { act: "light", to: "lit" }, sparked: { act: "light", to: "lit" } } },
      lit: { pose: {}, on: { tap: { act: "out", to: "off" }, deal: { act: "out", to: "off" } } },
    },
    acts: {
      light: { ms: 600, rows: { lit: [[0, null, 0], [200, null, 1]], glow: [[200, null, 0], [600, null, 1]] } },
      out: { ms: 600, rows: { glow: [[0, null, 1], [400, null, 0]], lit: [[400, null, 1], [600, null, 0]] } },
    },
    cooldown: 300,
  }, {
    slot: "E", names: { en: "Bell", zh: "铃", hant: "鈴" },
    parts: [{ id: "bell", box: BELL, origin: [20, 0], src: svg(BELL, `<path d="M20 0V12M10 32L14 14H26L30 32Z" fill="#c9a04a" stroke="#c9a04a"/>`) }],
    start: "rest",
    states: { rest: { pose: {}, on: { tap: { act: "ring", to: "rest", sparks: { slot: "R", at: 400 } }, trick20: { act: "ring", to: "rest" } } } },
    acts: {
      ring: {
        ms: 800, still: { pose: { bell: { transform: "rotate(9deg)" } }, ms: 1000 },
        rows: { bell: [[0, "rotate(0deg)"], [200, "rotate(9deg)"], [500, "rotate(-6deg)"], [800, "rotate(0deg)"]] },
      },
    },
    cooldown: 800,
  }],
};
export default art;
