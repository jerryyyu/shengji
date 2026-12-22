// The stand-in board's colours (`standIn.ts`): plain, and unlike Classic's.
import type { BoardTokens } from "../types";

export const STAND_IN: BoardTokens = {
  mat: ["#a3262b", "#78141b", "#470a11"],
  ink: "30, 5, 8",
  pillAlpha: 0.8,
  surface: "linear-gradient(115deg, rgba(255, 255, 255, 0.04), transparent 60%)",
  vignette: "rgba(20, 0, 4, 0.55)",
  tag: "rgba(30, 5, 8, 0.82)",
  emblem: "transparent",
  cardBack: ["#7a1f28", "#4a0f17", "#a8454d"],
  companionLight: "radial-gradient(closest-side, rgba(255, 246, 224, 0.22), rgba(255, 246, 224, 0.1) 50%, transparent)",
  rail: ["#2a1a1a", "#4a2e2a", "#1c1012"],
};
