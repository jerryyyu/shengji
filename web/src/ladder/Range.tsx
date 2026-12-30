import type { CSSProperties } from "react";
import { verdict, type Standing } from "./data";

/** The ratings a row of bars spans, and House R56's place among them. */
export interface Scale { low: number; high: number; benchmark: number }

export const at = (rating: number, { low, high }: Scale) =>
  Math.min(100, Math.max(0, 100 * (rating - low) / (high - low)));

/** A rating's likely range against House R56's line. A picture of numbers the text beside it gives. */
export default function Range({ bot, scale }: { bot: Standing; scale: Scale }) {
  const { rating, ci95, pinned } = bot;
  if (rating === null || !ci95) return null;
  const left = (x: number): CSSProperties => ({ left: `${at(x, scale)}%` });
  const classes = ["rng", pinned ? "" : verdict(ci95, scale.benchmark),
    ci95[0] < scale.low ? "off-l" : "", ci95[1] > scale.high ? "off-r" : ""];
  return <span className={classes.filter(Boolean).join(" ")} aria-hidden="true">
    <i className="r56" style={left(scale.benchmark)} />
    {!pinned && <>
      <i className="bar" style={{ ...left(ci95[0]), width: `${at(ci95[1], scale) - at(ci95[0], scale)}%` }} />
      <i className="low" style={left(ci95[0])} />
    </>}
    <i className="dot" style={left(rating)} />
  </span>;
}
