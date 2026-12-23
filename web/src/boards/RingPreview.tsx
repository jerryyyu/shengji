// The ring that comes with the board on the Collection's stage, round your own
// picture and large enough to see: under the whole table, across from the
// view's switch. It takes no room, so a board with no ring leaves no gap.
// Picture and ring arrive together, or not at all.
import { lazy, Suspense } from "react";
import type { ReactElement } from "react";
import { useAuth } from "../auth";
import { Portrait } from "../companion/Companion";
import { ownLook } from "../companion/own";
import { ringOf } from "./own";
import type { TableBoard } from "./registry";

const SIZE = 46;
type Worn = (props: { board: string; look: string }) => ReactElement;
const WornRing = lazy(() => import("./Rings").then(
  ({ default: Ring }): { default: Worn } => ({ default: ({ board, look }) => <><Portrait look={look} size={SIZE} /><Ring board={board} size={SIZE} /></> }),
  (): { default: Worn } => ({ default: () => <></> })));

export function RingPreview({ board }: { board: TableBoard }) {
  const { status, user } = useAuth();
  const ring = ringOf(board.id);
  return ring === undefined ? null : (
    <span className="ring-preview ringed" aria-hidden="true">
      <Suspense fallback={null}><WornRing board={ring} look={ownLook(status === "in" ? user : null)} /></Suspense>
    </span>
  );
}
