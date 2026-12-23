// What boards.mjs reads round the two plays in the middle of a table, judged: whether each card keeps its edge and the
// winning ring shows. A play it could not read is a fault, never a pass.

/** The two plays, by their place. */
export const SEATS = ["pos-top", "pos-bottom"];
/** The fewest readings that tell anything of a play, over the glass and over what lies round it. */
export const LEAST = 12;
/** The least a card's face stands out from what is beside it, the least the ring's gold does, and the least share of the ring that must. */
const [EDGE, RING, SHARE] = [3, 2.7, 0.95];
/** The most of a play's outline that may lie beside the wreath's lit lamps, which shine there on purpose. */
const LAMPS = 1 / 3;

const sound = (all) => all.length >= LEAST && all.every((c) => Number.isFinite(c) && c >= 1);
/** What is wrong with one play's readings `where` it lies. */
function lost({ face = {}, gold = {} }, where) {
  const read = { face: face[where] ?? [], gold: gold[where] ?? [] };
  const thin = Object.entries(read).filter(([, all]) => !sound(all));
  if (thin.length > 0) return thin.map(([what, all]) => `${where} ${what}: ${all.length} readings, not ${LEAST} sound ones`);
  const [edge, ring] = [Math.min(...read.face), read.gold.filter((c) => c >= RING).length / read.gold.length];
  return [...(edge < EDGE ? [`${where} edge ${edge.toFixed(2)}`] : []), ...(ring < SHARE ? [`${where} ring ${Math.round(100 * ring)}%`] : [])];
}

/** What is wrong with `plays`, each play's readings by its place: `cards` it holds, `of` points round it, `off` the picture or `lamps`
 *  beside a lamp among them, and for its `face` and its `gold` the contrast at each other point, over the `glass` and over the `rest`. */
export function faults(plays, cards) {
  return SEATS.flatMap((seat) => {
    const play = plays[seat];
    if (!play) return [`${seat}: not read`];
    return [
      ...(play.cards === cards ? [] : [`${play.cards} cards, not ${cards}`]),
      ...(play.off === 0 ? [] : [`${play.off} points off the picture`]),
      ...(play.lamps <= play.of * LAMPS ? [] : [`${play.lamps} of ${play.of} points beside a lamp`]),
      ...lost(play, "glass"), ...lost(play, "rest"),
    ].map((w) => `${seat}: ${w}`);
  });
}
