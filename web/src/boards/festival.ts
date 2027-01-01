// The days New Year Courtyard's lanterns are lit when you sit down: Spring
// Festival, from New Year's Eve to the Lantern Festival, by the device's
// own date.
//
// Each year's first day is listed, not worked out: a browser's own Chinese
// calendar is a day off in 2027 and in 2030, whose new moons come within
// minutes of midnight in China. The days are the Hong Kong Observatory's.
const NEW_YEARS_DAY = [
  "2027-02-06", "2028-01-26", "2029-02-13", "2030-02-03", "2031-01-23",
  "2032-02-11", "2033-01-31", "2034-02-19", "2035-02-08", "2036-01-28",
];
/** The Lantern Festival is this many days after the first. */
const LANTERNS = 14;

export function springFestival(now = new Date()): boolean {
  return NEW_YEARS_DAY.some((first) => {
    const [y, m, d] = first.split("-").map(Number);
    return now >= new Date(y, m - 1, d - 1) && now < new Date(y, m - 1, d + LANTERNS + 1);
  });
}
