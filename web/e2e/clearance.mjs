// How near anything comes to a board's small props, over a list of plays.

/** A prop is a circle of this radius inside its square, in the board's px. */
export const PROP = 22;

/** Measures every one of `cases` (`{ n }` cards a play) with `measure`, which gives each prop's distance to each thing on the page.
 *  `least` is each prop's smallest, for the log; `close` is every one under `PROP`, so that no failure stands in for another. */
export async function clearances(cases, measure) {
  const found = [];
  for (const c of cases) for (const { prop, name, d } of await measure(c)) found.push({ prop, n: c.n, name, d });
  const least = [0, 1, 2, 3].map((prop) => found.filter((f) => f.prop === prop).sort((a, b) => a.d - b.d)[0]);
  return { least, close: found.filter(({ d }) => d < PROP).map((f) => JSON.stringify(f)) };
}
