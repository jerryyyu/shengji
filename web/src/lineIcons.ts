// The app's small line icons, one 2px round stroke on a 24 grid in the
// text's colour, for controls whose mark would otherwise be an emoji or a
// font glyph that changes with the platform. LineIcon.tsx draws them in the
// app; the guide pages, static HTML, take the same marks as markup.

/** Each icon's path; `play` is filled, the rest are strokes. */
export const LINE_ICONS = {
  chat: "M5.5 4.5h13a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5H11l-4.5 3.5V16h-1A1.5 1.5 0 0 1 4 14.5V6a1.5 1.5 0 0 1 1.5-1.5z",
  pencil: "M4.5 19.5l1-4L15.5 5.5l3 3-10 10zM13.5 7.5l3 3",
  die: "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v11a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5v-11A2.5 2.5 0 0 1 6.5 4zM9 9h.01M12 12h.01M15 15h.01",
  flame: "M12 3.5c.6 3 4.5 4.8 4.5 9.5a4.5 4.5 0 0 1-9 0c0-2.2 1.2-3.7 2.2-4.6.2 1.5.9 2.4 1.8 2.9.6-2.8-.4-5.2.5-7.8z",
  back: "M14.5 6l-6 6 6 6",
  forward: "M9.5 6l6 6-6 6",
  first: "M6.5 6v12M17 6l-6 6 6 6",
  last: "M17.5 6v12M7 6l6 6-6 6",
  play: "M8 5.5v13l10.5-6.5z",
  pause: "M9 6v12M15 6v12",
  replay: "M5 12a7 7 0 1 0 2.05-4.95M5 4.5v3.5h3.5",
} as const;

export type LineIconName = keyof typeof LINE_ICONS;

/** Whether the icon is drawn filled as well as stroked. */
export const filled = (name: LineIconName) => name === "play";

/** The icon as SVG markup, for pages built as strings. */
export function lineIconSvg(name: LineIconName, cls = "line-icon"): string {
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true" fill="${filled(name) ? "currentColor" : "none"}" stroke="currentColor"`
    + ` stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${LINE_ICONS[name]}"/></svg>`;
}
