// What says a spot on a board can be tapped, on the table and in the
// Collection alike: a small still spark, cream over its own shade so it
// shows on any mat. Only this file knows what the mark looks like.
import { drawn } from "../drawing";

const POINT = "M0 -4L1.1 -1.1L4 0L1.1 1.1L0 4L-1.1 1.1L-4 0L-1.1 -1.1Z";
const { box: [x, y, width, height], src } = drawn([-5, -5, 10, 10],
  `<path d="${POINT}" transform="translate(.9 .9)" fill-opacity=".35"/><path d="${POINT}" fill="#fff7d6"/>`);

/** The mark with its middle at `at`, in the px of what it stands in. */
export function TapMark({ at }: { at: readonly [number, number] }) {
  return <img className="board-spark" src={src} style={{ left: at[0] + x, top: at[1] + y, width, height }} alt="" draggable={false} />;
}
