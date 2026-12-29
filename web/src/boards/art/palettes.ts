// The drawn boards' colours (`BoardTokens`), read before any art loads.
import { svg } from "../drawing";
import type { BoardTokens } from "../types";

const COMPANION_LIGHT = "radial-gradient(closest-side, rgba(255, 246, 224, 0.22), rgba(255, 246, 224, 0.1) 55%, transparent)";

export const NEWYEAR: BoardTokens = {
  mat: ["#a3262b", "#78141b", "#470a11"],
  ink: "30, 5, 8",
  pillAlpha: 0.8,
  textDim: "#f0cfc9",
  surface: "linear-gradient(115deg, rgba(255, 255, 255, 0.08), transparent 28%, transparent 72%, rgba(255, 255, 255, 0.04))",
  vignette: "rgba(20, 0, 4, 0.55)",
  tag: "rgba(30, 5, 8, 0.82)",
  emblem: "transparent",
  cardBack: ["#2a1a1a", "#170d0d", "#c9a04a"],
  companionLight: COMPANION_LIGHT,
};

export const MARKET: BoardTokens = {
  mat: ["#2a4f5e", "#183743", "#0b2029"],
  ink: "5, 18, 24",
  pillAlpha: 0.78,
  textDim: "#c5d8de",
  vignette: "rgba(0, 8, 12, 0.55)",
  tag: "rgba(5, 18, 24, 0.82)",
  emblem: "transparent",
  cardBack: ["#2f6f78", "#1f4f58", "#5fa3ac"],
};

export const KOI: BoardTokens = {
  mat: ["#1a7096", "#0f5274", "#062d48"],
  ink: "3, 20, 30",
  pillAlpha: 0.78,
  textDim: "#cfe3ee",
  surface: "radial-gradient(ellipse 62% 48% at 16% 0%, rgba(190, 235, 255, 0.13), transparent 70%), linear-gradient(118deg, transparent 15%, rgba(170, 225, 250, 0.075) 22%, rgba(170, 225, 250, 0.075) 29%, transparent 37%), linear-gradient(118deg, transparent 44%, rgba(170, 225, 250, 0.06) 49%, rgba(170, 225, 250, 0.06) 55%, transparent 61%), linear-gradient(118deg, transparent 70%, rgba(170, 225, 250, 0.05) 77%, rgba(170, 225, 250, 0.05) 84%, transparent 91%), radial-gradient(ellipse 120% 100% at 50% 46%, transparent 52%, rgba(2, 18, 34, 0.42))",
  vignette: "rgba(0, 12, 26, 0.62)",
  tag: "rgba(3, 20, 30, 0.82)",
  emblem: "transparent",
  cardBack: ["#175a78", "#0c3a54", "#8fc8e0"],
  companionLight: COMPANION_LIGHT,
};

/** Everything Teahouse takes from its mat's colour: plum. Another mat is another set of these, and nothing in its art. */
const PLUM = {
  mat: ["#6b2c58", "#451a3a", "#1f0a1b"], ink: "24, 8, 20", dark: "14, 2, 12", sheen: "255, 196, 190", dim: "#e6cfe0",
} as const;
/** The threads of the grain: how far down each is, its bow, its width and its strength in thousandths. They gather and part, as wood's do. */
const THREADS = [[9, 5, 1.6, 26], [14, 6, 0.8, 34], [22, 8, 2.6, 18], [41, 10, 1.2, 22], [71, 9, 3.4, 14], [79, 8, 1, 30], [84, 7, 0.7, 34], [112, 3, 2.2, 16], [139, -4, 1.4, 24],
  [146, -6, 0.8, 32], [158, -8, 3, 16], [187, -9, 1.2, 22], [213, -7, 2.8, 14], [219, -6, 0.9, 32], [243, -2, 1.8, 20], [278, 3, 1, 26], [285, 4, 2.4, 16]] as const;
/** The lacquer's own grain, faint, in `rgb`: a tile that meets itself on every side. */
const grain = (rgb: string): string => `url("${svg([0, 0, 900, 300], `<g fill="none" stroke="rgb(${rgb})">${THREADS.map(([y, bow, wide, strong]) =>
  `<path d="M0 ${y}C150 ${y + bow} 300 ${y + bow} 450 ${y}S750 ${y - bow} 900 ${y}" stroke-width="${wide}" stroke-opacity="${strong / 1000}"/>`).join("")}</g>`)}")`;
/** The lamp is at the upper right; two bands of its light lie across the lacquer. */
export const TEAHOUSE: BoardTokens = {
  mat: PLUM.mat,
  ink: PLUM.ink,
  pillAlpha: 0.8,
  textDim: PLUM.dim,
  surface: `${grain(PLUM.sheen)}, radial-gradient(ellipse 54% 62% at 88% 4%, rgba(255, 186, 120, 0.2), transparent 72%), linear-gradient(118deg, transparent 16%, rgba(${PLUM.sheen}, 0.055) 24%, rgba(${PLUM.sheen}, 0.055) 31%, transparent 40%), linear-gradient(118deg, transparent 52%, rgba(${PLUM.sheen}, 0.035) 60%, rgba(${PLUM.sheen}, 0.035) 66%, transparent 75%), radial-gradient(ellipse 120% 100% at 50% 46%, transparent 52%, rgba(${PLUM.dark}, 0.46))`,
  vignette: `rgba(${PLUM.dark}, 0.6)`,
  tag: `rgba(${PLUM.ink}, 0.82)`,
  emblem: "transparent",
  // celadon, on any mat
  cardBack: ["#dcefe4", "#b4d6c6", "#3a8272"],
  cardBackLine: "rgba(42, 109, 96, 0.34)",
  companionLight: COMPANION_LIGHT,
};

export const WINTER: BoardTokens = {
  mat: ["#2c4484", "#1b2c5e", "#0c1636"],
  ink: "5, 10, 28",
  pillAlpha: 0.8,
  textDim: "#cfd9ee",
  // the moon's side and the shade round the edge; the snow itself is the art's own (`ground`, art/winter.ts)
  surface: "radial-gradient(ellipse 58% 46% at 14% 0%, rgba(200, 220, 255, 0.11), transparent 70%), radial-gradient(ellipse 120% 100% at 50% 44%, transparent 54%, rgba(2, 6, 22, 0.46))",
  vignette: "rgba(0, 4, 18, 0.60)",
  tag: "rgba(5, 10, 28, 0.82)",
  emblem: "transparent",
  cardBack: ["#f1f4f8", "#dfe5ee", "#2c4484"],
  cardBackLine: "rgba(44, 90, 168, 0.36)",
};

export const MOON: BoardTokens = {
  mat: ["#5a3a9e", "#3a2466", "#1b1034"],
  ink: "13, 8, 26",
  pillAlpha: 0.8,
  textDim: "#dcd2ee",
  vignette: "rgba(7, 3, 20, 0.55)",
  tag: "rgba(13, 8, 26, 0.84)",
  emblem: "transparent",
  // the back's own lines are its picture's (art/moon/moon.css)
  cardBack: ["#5f479f", "#2f1e5a", "#d9b06c"],
};

/** The one pale mat: inkwash.css closes each card's edge on it with a shadow, and darkens the marks drawn for a dark one. */
export const INKWASH: BoardTokens = {
  mat: ["#cbc4b2", "#b7af9c", "#968e7a"],
  ink: "29, 30, 34",
  pillAlpha: 0.84,
  textDim: "#2c2a25",
  surface: "radial-gradient(ellipse 46% 30% at 22% 8%, rgba(255, 252, 240, 0.2), transparent 70%), radial-gradient(ellipse 40% 26% at 78% 62%, rgba(255, 252, 240, 0.1), transparent 70%)",
  vignette: "rgba(58, 46, 26, 0.34)",
  tag: "rgba(29, 30, 34, 0.84)",
  emblem: "transparent",
  cardBack: ["#2a2b30", "#17181b", "#c9421a"],
  cardBackLine: "rgba(236, 231, 218, 0.13)",
  companionLight: "radial-gradient(closest-side, rgba(255, 250, 236, 0.5), rgba(255, 250, 236, 0.2) 55%, transparent)",
};
