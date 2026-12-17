// The values the static guide pages draw with, mirrored from tokens.css.
// The guides render standalone HTML at build time (scripts/build_guides.ts),
// where the app's custom properties do not exist, so they read the values
// here; tokensCss.test.ts holds every entry equal to its `--name` in
// tokens.css. Keys are the token names in camelCase.

export const TOK = {
  appcardDim: "#6e6e73",
  appcardEdge: "#e3e3e6",
  appcardFace: "#ffffff",
  appcardGet: "#eef0f4",
  appcardInk: "#111111",
  appcardLink: "#0062cc",
  appcardShadow: "0 4px 14px rgba(0, 0, 0, 0.25)",
  edgeRaised: "#3a4250",
  felt2: "#1d5638",
  gold: "#f2c14e",
  goldFaceHi: "#8a6a22",
  goldFaceLo: "#6b5219",
  goldInk: "#fff3cf",
  ground: "#14171e",
  guideBad: "#c2414f",
  guideBadInk: "#ff8a98",
  guideFeltHi: "#2a7049",
  guideFeltLo: "#164530",
  guideGood: "#3f9d6b",
  guideGoodInk: "#7bd69e",
  guideGoodWash: "#1f3328",
  guideHere: "#2c2a1c",
  guideLabel: "#d3d8e0",
  guidePick: "#3a3320",
  guideRedInk: "#ff7a8a",
  guideTeamLo: "#4a6fa8",
  page: "#1b1f27",
  raised: "#242a35",
  team0: "#5b9dff",
  text: "#e9ecf2",
  text2: "#c3cad6",
  textDim: "#9aa3b2",
} as const;

/** `hex` (#rrggbb) at `a` opacity, as an rgba() the guide's CSS can use. */
export function alpha(hex: string, a: number): string {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}
