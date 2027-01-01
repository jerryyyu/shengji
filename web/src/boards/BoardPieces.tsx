// The row of chips under the Collection's stage, as a companion's moves have
// theirs: one for each widget of the board, which plays it on the stage.
import type { RefObject } from "react";
import { useT } from "../i18n";
import type { StageHandle } from "./BoardStage";
import { nameOf } from "./names";
import type { TableBoard } from "./registry";
import { useArt } from "./useArt";

export function BoardPieces({ board, stage }: { board: TableBoard; stage: RefObject<StageHandle | null> }) {
  const t = useT();
  const art = useArt(board);
  // from the left as they stand on the table
  const pieces = [...(art?.widgets ?? [])].sort((a, b) => a.slot.localeCompare(b.slot));
  return (
    <div className="char-poses board-pieces" role="group" aria-label={nameOf(board.names)}>
      {pieces.map(({ slot, names }) => (
        <button key={slot} type="button" className="char-move" aria-label={t("home.playPiece", { name: nameOf(names) })}
                onPointerDown={() => stage.current?.ready()} onClick={() => stage.current?.play(slot)}>{nameOf(names)}</button>
      ))}
    </div>
  );
}
