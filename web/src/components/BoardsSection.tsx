import { useState } from "react";
import type { AuthUser } from "../auth";
import { BoardStage, BoardStrip, nameOf } from "../boards/BoardStage";
import type { BoardView } from "../boards/BoardStage";
import { BOARDS, productOf } from "../boards/registry";
import type { TableBoard } from "../boards/registry";
import { useBoard } from "../boards/use";
import { putBoard } from "../companion/writes";
import { Segmented } from "../home/HomeShell";
import { useT } from "../i18n";
import type { ShopState } from "../store/shop";
import { telemetry } from "../telemetry";
import { showToast } from "../toast";
import { Tick, UseButton } from "./CharacterPage";
import { BuyFoot, useBuyLine } from "./StoreFoot";

/** One board's tile: the middle of its table, its name and, on sale, its
 *  price; the tick is the one in use, the ring the one on the stage. */
function BoardTile({ board, price, dim, worn, selected, arrive, onOpen, onArrived }: {
  board: TableBoard; price?: string | undefined; dim?: boolean; worn?: boolean; selected: boolean; arrive?: boolean;
  onOpen: () => void; onArrived?: () => void;
}) {
  return (
    <button type="button" aria-pressed={selected ? "true" : "false"} onClick={onOpen}
            className={`coll-tile${dim ? " dim" : ""}${arrive ? " arrive" : ""}${selected ? " selected" : ""}`}
            onAnimationEnd={(e) => { if (e.currentTarget === e.target) onArrived?.(); }}>
      <span className="coll-tile-stage"><BoardStrip board={board} />{worn ? <Tick /> : null}</span>
      <span className="coll-tile-name">{nameOf(board.names)}</span>
      {price ? <span className="coll-tile-sub gold">{price}</span> : null}
    </button>
  );
}

/** The Collection's boards, laid out as its companions are: the selected
 *  board on the stage, its one status line and one button, then Yours, the
 *  ones on sale and the ones coming. A board that StoreKit did not price, or
 *  that this viewer cannot buy, is coming; selected, it is shown live with
 *  no button. */
export default function BoardsSection({ user, shop, onPick }: {
  user: AuthUser | null; shop: ShopState;
  /** A tile was tapped: the page brings the stage back into view. */
  onPick: () => void;
}) {
  const t = useT();
  const inUse = useBoard();
  const [picked, setPicked] = useState<TableBoard | null>(null);
  const [view, setView] = useState<BoardView>("table");
  const [arrived, setArrived] = useState<string | null>(null);
  const owns = (b: TableBoard) => b.sale === "free" || (user?.products ?? []).some((p) => p === productOf(b));
  const priceOf = (b: TableBoard): string | undefined => {
    const product = productOf(b);
    return product && shop.shown && !owns(b) ? shop.prices[product] : undefined;
  };
  const board = picked ?? inUse;
  const product = productOf(board);
  const owned = owns(board);
  const onSale = !!priceOf(board);
  const buyLine = useBuyLine(onSale ? product : undefined, owned);

  const select = (b: TableBoard) => {
    telemetry.tap("board_tile");
    buyLine.clear();
    setPicked(b);
    onPick();
  };
  const use = () => {
    setPicked(null);
    putBoard(board.id).then((ok) => { if (ok) telemetry.tap("board_use"); }, (err: unknown) => {
      showToast(err instanceof Error ? err.message : String(err));
    });
  };
  const button = owned ? (
    <UseButton ownership={!user ? "guest" : board === inUse ? "equipped" : "owned"} onUse={use} />
  ) : onSale && product && !buyLine.hidden ? (
    <BuyFoot product={product} shop={shop} onStatus={buyLine.say} onOwned={() => setArrived(board.id)} />
  ) : null;

  const yours = BOARDS.filter(owns).sort((a, b) => Number(b === inUse) - Number(a === inUse));
  const forSale = BOARDS.filter(priceOf);
  const soon = BOARDS.filter((b) => !owns(b) && !priceOf(b));
  const tile = (b: TableBoard) => (
    <BoardTile key={b.id} board={b} price={priceOf(b)} dim={!owns(b) && !priceOf(b)} worn={b === inUse} selected={b === board}
               arrive={arrived === b.id} onArrived={() => setArrived(null)} onOpen={() => select(b)} />
  );
  return (
    <>
      <div className="coll-stage-host">
        <div className="char-view">
          <Segmented label={`${t("home.viewTable")} · ${t("home.viewCloseUp")}`} value={view} onChange={setView}
                     options={[{ value: "table", label: t("home.viewTable") }, { value: "closeUp", label: t("home.viewCloseUp") }]} />
        </div>
        <div className="char-page">
          <BoardStage key={board.id} board={board} view={view} />
          <p className="coll-status" role="status">
            {buyLine.text || (owned || onSale ? nameOf(board.names) : t("home.statusLine", { name: nameOf(board.names), how: t("home.comingSoon") }))}
          </p>
          {button}
        </div>
      </div>
      <h2 className="coll-section">{t("home.yours")}</h2>
      <div className="coll-grid coll-yours">{yours.map(tile)}</div>
      {forSale.length > 0 ? (
        <>
          <h2 className="coll-section">{t("home.moreBoards")}</h2>
          <div className="coll-grid coll-more">{forSale.map(tile)}</div>
        </>
      ) : null}
      {soon.length > 0 ? (
        <>
          <h2 className="coll-section">{t("home.comingSoon")}</h2>
          <div className="coll-grid coll-soon">{soon.map(tile)}</div>
        </>
      ) : null}
    </>
  );
}
