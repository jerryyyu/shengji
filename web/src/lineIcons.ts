// The app's small line icons, one 2px round stroke on a 24 grid in the
// text's colour, for controls whose mark would otherwise be an emoji or a
// font glyph that changes with the platform. LineIcon.tsx draws them.

/** Each icon's path, drawn as a stroke. */
export const LINE_ICONS = {
  chat: "M5.5 4.5h13a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5H11l-4.5 3.5V16h-1A1.5 1.5 0 0 1 4 14.5V6a1.5 1.5 0 0 1 1.5-1.5z",
  pencil: "M4.5 19.5l1-4L15.5 5.5l3 3-10 10zM13.5 7.5l3 3",
} as const;

export type LineIconName = keyof typeof LINE_ICONS;
