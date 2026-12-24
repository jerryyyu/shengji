import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth";
import type { AuthUser } from "../auth";
import { BoardPieces } from "../boards/BoardPieces";
import { BoardStage } from "../boards/BoardStage";
import type { StageHandle } from "../boards/BoardStage";
import { BoardTilePicture } from "../boards/BoardTile";
import { nameOf } from "../boards/names";
import { ringOf } from "../boards/own";
import { BOARDS, playable, previewed, productOf } from "../boards/registry";
import type { TableBoard } from "../boards/registry";
import { useBoard } from "../boards/use";
import { previewGift } from "../gift/moment";
import { ownLook } from "../companion/own";
import { prefersReducedMotion } from "../motion";
import { putBoard } from "../companion/writes";
import { useT } from "../i18n";
import type { ShopState } from "../store/shop";
import { useBuyLine } from "../store/useBuyLine";
import { useOffer } from "../store/usage";
import { telemetry } from "../telemetry";
import { showToast } from "../toast";
import { StatusLine, Tick, UseButton, ViewSwitch, provenanceLine } from "./CharacterPage";
import type { StageView } from "./CharacterPage";
import { ProfileCircle } from "./ProfileCircle";
import { KeepLine } from "./SignInLine";
import { BuyFoot } from "./StoreFoot";

/** One board's tile: the middle of its table, its card back, its name and its price on
 *  sale, or Coming soon; the tick is the one in use, the ring the one on the stage, which is lit. */
function BoardTile({ board, price, soon, worn, selected, moment, arrive, onOpen, onArrived }: {
  board: TableBoard; price?: string | undefined; soon?: string | undefined; worn?: boolean; selected: boolean; moment: number; arrive?: boolean;
  onOpen: () => void; onArrived?: () => void;
}) {
  return (
    <button type="button" aria-pressed={selected ? "true" : "false"} onClick={onOpen}
            className={`coll-tile${soon ? " dim" : ""}${arrive ? " arrive" : ""}${selected ? " selected" : ""}`}
            onAnimationEnd={(e) => { if (e.currentTarget === e.target) onArrived?.(); }}>
      <span className="coll-tile-stage"><BoardTilePicture board={board} lit={selected} moment={moment} />{worn ? <Tick /> : null}</span>
      <span className="coll-tile-name">{nameOf(board.names)}</span>
      {price ? <span className="coll-tile-sub gold">{price}</span> : null}
      {soon ? <span className="coll-tile-sub">{soon}</span> : null}
    </button>
  );
}

/** The boards listed for `user`: one still being made is in nobody's list but an account's given it to look at. */
const listedFor = (user: AuthUser | null) => BOARDS.filter((b) => playable(b) || previewed(b, user?.boards_preview));

/** Every listed board as this viewer may have it: `yours` (the one in use first),
 *  `forSale`, with StoreKit's price or, on the website, in the app, and `soon`, everything else, one the
 *  server holds back (`held`) included. While the store has not settled, only those held back are known to be coming. */
function shelves(inUse: TableBoard, user: AuthUser | null, shop: ShopState, held: readonly string[] = []) {
  const products = user?.products ?? [];
  const listed = listedFor(user);
  const owns = (b: TableBoard) => b.sale === "free" || b.sale === "soon" || products.some((p) => p === productOf(b));
  const priceOf = (b: TableBoard) => (shop.shown && !owns(b) && !held.includes(b.id) ? shop.prices[productOf(b) ?? ""] : undefined);
  const sold = (b: TableBoard) => !!priceOf(b) || (shop.inApp && !owns(b) && !held.includes(b.id));
  return {
    priceOf,
    yours: listed.filter(owns).sort((a, b) => Number(b === inUse) - Number(a === inUse)),
    forSale: listed.filter(sold),
    soon: listed.filter((b) => !owns(b) && !sold(b) && (shop.settled || held.includes(b.id))),
  };
}

/** The status line and the one button of the board on the stage: Use, In
 *  use or Sign in to use for one owned, Buy for one on sale, and Coming soon,
 *  which does nothing, for one coming. */
function BoardFoot({ board, shelf, user, shop, inUse, onOwned, onUsed }: {
  board: TableBoard; shelf: ReturnType<typeof shelves>; user: AuthUser | null; shop: ShopState; inUse: boolean;
  onOwned: () => void; onUsed: () => void;
}) {
  const t = useT();
  const name = nameOf(board.names);
  const product = shelf.forSale.includes(board) ? productOf(board) : null;
  const line = useBuyLine(product);
  const use = () => {
    onUsed();
    putBoard(board.id).then((ok) => { if (ok) telemetry.tap("board_use"); }, (err: unknown) => {
      showToast(err instanceof Error ? err.message : String(err));
    });
  };
  const soon = shelf.soon.includes(board);
  const mine = user ? "owned" : "guest";
  return (
    <>
      <StatusLine text={soon ? "" : line.text} name={name}
                  how={soon ? t("home.comingSoon") : provenanceLine(t, { product: productOf(board), unlocked: shelf.yours.includes(board), needs: null }, user)} />
      {soon ? <div className="coll-use-row"><button type="button" className="btn big coll-use done" disabled>{t("home.comingSoon")}</button></div> : null}
      {shelf.yours.includes(board) ? <UseButton ownership={inUse ? "equipped" : mine} onUse={use} /> : null}
      <KeepLine product={productOf(board)} />
      {product && !line.hidden ? <BuyFoot product={product} shop={shop} onStatus={line.say} onOwned={onOwned} /> : null}
    </>
  );
}

/** Ms a tile's own answer to a tap is watched before the page goes up to the stage. */
const LINGER_MS = 450;

/** Which tile was tapped last, as `BoardTilePicture` counts its `moment`; and the page's way up to the stage, once that has been seen,
 *  unless the player has put a finger down or turned the wheel since: the page is theirs then. */
function useTileTaps(onLeave: () => void) {
  const [tapped, setTapped] = useState<{ id: string | null; n: number }>({ id: null, n: 0 });
  const leaving = useRef(0);
  useEffect(() => {
    const stay = () => { window.clearTimeout(leaving.current); };
    const theirs = ["touchstart", "wheel"] as const;
    for (const move of theirs) window.addEventListener(move, stay, { passive: true, capture: true });
    return () => {
      stay();
      for (const move of theirs) window.removeEventListener(move, stay, { capture: true });
    };
  }, []);
  return {
    momentOf: (b: TableBoard) => (tapped.id === b.id ? tapped.n : 0),
    // any tap keeps the page where it is, one before it that was about to leave included
    tap: (b: TableBoard) => {
      window.clearTimeout(leaving.current);
      setTapped(({ n }) => ({ id: b.id, n: n + 1 }));
    },
    leave: () => {
      leaving.current = window.setTimeout(onLeave, prefersReducedMotion() ? 0 : LINGER_MS);
    },
  };
}

/** Calls `act` on the third call within a second of the first. */
function useThirdTap(act: () => void): () => void {
  const taps = useRef<number[]>([]);
  return () => {
    const now = Date.now();
    taps.current = [...taps.current.filter((t) => now - t < 1000), now];
    if (taps.current.length < 3) return;
    taps.current = [];
    act();
  };
}

/** The Collection's boards, laid out as its companions are: the selected
 *  board on the stage, its one status line and one button, then Yours and
 *  the rest: the ones on sale, then the ones coming. A board that StoreKit did
 *  not price, or that this viewer cannot buy, is coming; selected, it is shown
 *  live. */
export default function BoardsSection({ user, shop, start, onPick }: {
  user: AuthUser | null; shop: ShopState;
  /** The board a link opened the page on. */
  start?: string | null;
  /** A tile was tapped: the page brings the stage back into view. */
  onPick: () => void;
}) {
  const t = useT();
  const inUse = useBoard();
  const [picked, setPicked] = useState<TableBoard | null>(listedFor(user).find((b) => b.id === start) ?? null);
  const [view, setView] = useState<StageView>("inGame");
  const stage = useRef<StageHandle>(null);
  const [arrived, setArrived] = useState<string | null>(null);
  // one no longer given to look at leaves the stage with its tile
  const board = listedFor(user).find((b) => b === picked) ?? inUse;
  const ring = ringOf(board.id);
  const account = useAuth();
  const shelf = shelves(inUse, user, shop, (user ?? account).boards_soon);
  useOffer("table", shop, { forSale: shelf.forSale.length > 0, soon: shelf.soon.length > 0 });

  const { momentOf, tap, leave } = useTileTaps(onPick);
  const replay = useThirdTap(() => { if (user) previewGift(user); });
  const select = (b: TableBoard) => {
    tap(b);
    // selected already, its tile stays under the finger: it plays again, and the page is not scrolled away
    if (b === board && user?.gift_preview === b.id) { replay(); return; }
    telemetry.tap("board_tile");
    if (b === board) return;
    setPicked(b);
    leave();
  };
  const row = (title: string, className: string, boards: readonly TableBoard[]) => (boards.length === 0 ? null : (
    <>
      <h2 className="coll-section">{title}</h2>
      <div className={`coll-grid ${className}`}>
        {boards.map((b) => (
          <BoardTile key={b.id} board={b} price={shelf.priceOf(b)} soon={shelf.soon.includes(b) ? t("home.comingSoon") : undefined} worn={b === inUse} selected={b === board} moment={b === board ? momentOf(b) : 0}
                     arrive={arrived === b.id} onArrived={() => setArrived(null)} onOpen={() => select(b)} />
        ))}
      </div>
    </>
  ));
  return (
    <div className="boards">
      <div className="coll-stage-host">
        <ViewSwitch view={view} onView={setView} />
        <BoardStage key={board.id} board={board} view={view} ref={stage} />
      </div>
      <BoardPieces board={board} stage={stage} />
      <ProfileCircle look={ring ? ownLook(user) : null} ring={ring} />
      <BoardFoot key={board.id} board={board} shelf={shelf} user={user} shop={shop} inUse={board === inUse}
                 onOwned={() => setArrived(board.id)} onUsed={() => setPicked(null)} />
      {row(t("home.yours"), "coll-yours", shelf.yours)}
      {row(t("home.moreBoards"), "coll-more", [...shelf.forSale, ...shelf.soon])}
    </div>
  );
}
