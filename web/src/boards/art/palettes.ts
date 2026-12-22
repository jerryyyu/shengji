// The drawn boards' colours (`BoardTokens`), read before any art loads.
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
  rail: ["#2a1a1a", "#4a2e2a", "#1c1012"],
};
