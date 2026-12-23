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
};

export const MARKET: BoardTokens = {
  mat: ["#2a4f5e", "#183743", "#0b2029"],
  ink: "5, 18, 24",
  pillAlpha: 0.78,
  textDim: "#c5d8de",
  surface: "repeating-linear-gradient(0deg, rgba(255, 255, 255, 0.04) 0 1px, transparent 1px 14px), repeating-linear-gradient(90deg, rgba(255, 255, 255, 0.04) 0 1px, transparent 1px 14px)",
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

export const WINTER: BoardTokens = {
  mat: ["#2c4484", "#1b2c5e", "#0c1636"],
  ink: "5, 10, 28",
  pillAlpha: 0.8,
  textDim: "#cfd9ee",
  surface: "radial-gradient(ellipse 58% 46% at 14% 0%, rgba(200, 220, 255, 0.11), transparent 70%), radial-gradient(ellipse 34% 15% at 27% 63%, rgba(205, 222, 255, 0.075), transparent 72%), radial-gradient(ellipse 30% 13% at 73% 30%, rgba(205, 222, 255, 0.06), transparent 72%), radial-gradient(ellipse 40% 12% at 62% 72%, rgba(205, 222, 255, 0.065), transparent 72%), linear-gradient(176deg, transparent 58%, rgba(205, 222, 255, 0.05) 78%, transparent 96%), radial-gradient(ellipse 120% 100% at 50% 44%, transparent 54%, rgba(2, 6, 22, 0.46))",
  vignette: "rgba(0, 4, 18, 0.60)",
  tag: "rgba(5, 10, 28, 0.82)",
  emblem: "transparent",
  cardBack: ["#f1f4f8", "#dfe5ee", "#2c4484"],
};
