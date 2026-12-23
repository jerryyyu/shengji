import { Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useAuth } from "../auth";
import { appStoreUrl } from "../appStore";
import { COMPANIONS, COMPANION_KINDS, COMPANION_PRODUCTS, FREE_KINDS, SOLD_LOOKS, isKind, lookCatalogue, lookId, parseLook, yoursOrder } from "../companion/look";
import type { Colour, CompanionKind, LookEntry } from "../companion/look";
import { Companion } from "../companion/Companion";
import { ownLook } from "../companion/own";
import { lookAccount, markLooksSeen, markSeen, newLooks } from "../companion/seen";
import { equip, intend, refreshAccount } from "../companion/writes";
import { boardsShown } from "../boards/own";
import { isBoard } from "../boards/registry";
import { optional } from "../optional";
import { useOffer } from "../store/usage";
import { Segmented } from "../home/HomeShell";
import LargeTitlePage from "../home/LargeTitlePage";
import { WIDE, settleCollectionItem, useCollectionItem } from "../home/route";
import { useTabScroll, viewerScope } from "../home/session";
import { useT } from "../i18n";
import { isNative } from "../native";
import { prefersReducedMotion } from "../motion";
import { useMediaQuery } from "../phoneLayout";
import { reloadShopPrices, useShop } from "../store/shop";
import { useBuyLine } from "../store/useBuyLine";
import { forgetBought } from "../store/keep";
import { useFirstUse } from "../store/firstUse";
import { showToast } from "../toast";
import { telemetry, useScreen } from "../telemetry";
import CharacterPage, { SHORT_SCREEN, Stage, StatusLine, Tick, ViewSwitch, kindName, stageSize, useStageView } from "./CharacterPage";
import { ProfileCircle } from "./ProfileCircle";
import { Said } from "./SignInLine";
import { BuyFoot, RestoreRow } from "./StoreFoot";
import { materialOf } from "../companion/flair";
import "../companion/collection.css";

// loaded only by a viewer shown the boards who opens them
const BoardsSection = optional(() => import("./BoardsSection"));

/** How long a smooth scroll back to the stage may take before it is finished at once. */
const SCROLL_UP_MS = 700;

/** One character's tile in the grid: its figure standing still on felt
 *  (only the stage's figure moves at rest, so a page left open draws no
 *  frames), its name, and in More companions its price. A tap hops
 *  the tile's figure once. A ring marks the one selected
 *  into the stage, the tick the one in use,
 *  and "New" one with a colour newly unlocked and not yet seen; a tile just
 *  bought rises into Yours (`arrive`). */
function Tile({ kind, colour, label, sub, gold, dim, worn, isNew, selected, arrive, onOpen, onArrived }: {
  kind: CompanionKind; colour: Colour; label: string; sub?: string; gold?: boolean; dim?: boolean;
  worn?: boolean; isNew?: boolean; selected?: boolean; arrive?: boolean; onOpen: () => void; onArrived?: () => void;
}) {
  const t = useT();
  const [hop, setHop] = useState(0);
  return (
    <button type="button" className={`coll-tile${dim ? " dim" : ""}${arrive ? " arrive" : ""}${selected ? " selected" : ""}${materialOf(kind) ? " foil" : ""}`}
            aria-pressed={selected ? "true" : "false"} onClick={() => { setHop((n) => n + 1); onOpen(); }}
            onAnimationEnd={(e) => { if (e.currentTarget === e.target) onArrived?.(); }}>
      <span className="coll-tile-stage">
        <Companion key={hop} kind={kind} colour={colour} size={88} state={hop ? "hop" : "idle"} idle="rest"
                   onPoseEnd={() => setHop(0)} />
        {worn ? <Tick /> : null}
        {isNew ? <span className="coll-new">{t("home.new")}</span> : null}
      </span>
      <span className="coll-tile-name">{label}</span>
      {sub ? <span className={`coll-tile-sub${gold ? " gold" : ""}`}>{sub}</span> : null}
    </button>
  );
}

/** The Collection tab: one page. At the top, the selected character (the
 *  one in use until a tile is tapped) live on felt: its moves cycle by
 *  themselves and a tap plays its special. Under it, its colours, Try on your
 *  table, the one status line and the one button (Use, In use, the unlock
 *  line, Buy, Sign in to buy, or Get the app; before the first Play in the
 *  app a Use makes its own account, `useFirstUse`); then the
 *  grid. Yours: the free companions and the ones bought, a tick on the one in
 *  use, the one in use first and the rest by last use (`yoursOrder`). Where the store can sell (`useShop`), More companions: the store's
 *  characters with StoreKit's price, and Restore purchases as the
 *  last row; a guest sees them too, and signs in to buy; on the website they
 *  have no price, and the button is Get the app. Where nothing is sold (the
 *  store off, the China mainland storefront), Coming soon: the store's
 *  characters not owned, muted, with no price and no button; selected, the
 *  stage shows the character live with the one status line Coming soon. A
 *  guest on the website also gets one Get the app row. A tap on a tile selects it into the
 *  stage, in place (a ring marks the selected tile; the page scrolls back
 *  up to the stage); a purchase sends its tile up into Yours. A
 *  link to `#/collection/<kind>` selects that character and leaves the plain
 *  address. A colour newly unlocked marks its character's tile and its own
 *  swatch "New"; selecting that character, or putting the colour in use,
 *  records it as seen (which clears the tab's dot), and its swatch keeps the
 *  mark for this visit until tapped. */
export default function CollectionPage() {
  const t = useT();
  const account = useAuth();
  const user = account.status === "in" ? account.user : null;
  const phone = !useMediaQuery(WIDE);
  const short = useMediaQuery(SHORT_SCREEN);
  const scroller = useTabScroll("collection", true);
  useScreen("collection");
  // a Use whose account is still being made is shown at once, as any other is
  const first = useFirstUse();
  const inUse = lookId(parseLook(first.look ?? ownLook(user)));
  const shop = useShop();
  // the store's characters are listed as on sale: here, or, on the website, in the app
  const offered = shop.shown || shop.inApp;
  const looks = lookCatalogue({ rounds: user?.rounds_played ?? 0, ranked_wins: user?.ranked_wins ?? 0, ranked_games: user?.ranked_games ?? 0 },
                              inUse, user || !offered ? user?.looks : SOLD_LOOKS);
  const worn = parseLook(inUse);
  // the character the player picked; null follows the one in use
  const [picked, setPicked] = useState<CompanionKind | null>(null);
  const [shown, setShown] = useState<string>(inUse);
  const [arrived, setArrived] = useState<CompanionKind | null>(null);
  // Restore's answer is said on its own row's line, Buy's on the stage's (`useBuyLine`)
  const [restored, setRestored] = useState("");
  const [cheer, setCheer] = useState(0);
  const [section, setSection] = useState<"companions" | "boards">("companions");
  // a selection the player made swaps the stage with a short crossfade
  const [swaps, setSwaps] = useState(0);
  // every tap on a tile, the selected one's too: each plays its character's way in on the stage
  const [taps, setTaps] = useState(0);
  const who = lookAccount(user);
  // Restore's answer goes with the session it was for
  const session = viewerScope(account);
  useEffect(() => { setRestored(""); }, [session]);
  useEffect(() => forgetBought, []);
  // the looks new on this visit for this viewer, marked until tapped; another
  // viewer signed in on the open page starts a visit of its own
  const [visit, setVisit] = useState<{ who: string | null; ids: string[] }>(
    () => ({ who, ids: who === null ? [] : newLooks(who, user?.looks) }));
  const fresh = visit.who === who ? visit.ids : [];
  const entriesOf = (k: CompanionKind) => looks.filter((l) => parseLook(l.id).kind === k);
  const owns = (k: CompanionKind) => !COMPANION_PRODUCTS[k] || entriesOf(k).some((e) => e.unlocked);
  const colourOf = (k: CompanionKind): Colour => (worn.kind === k ? worn.colour : COMPANIONS[k][0]);

  // A pick must still be one this viewer may see: its character still listed
  // (a refund, a revocation or another account takes an owned one away), and
  // a store character only while the store is shown. One that is not gives
  // the stage back to the one in use.
  // Where the store cannot sell, its characters show as Coming soon instead:
  // a tile and the stage, with no price and no button.
  // A store character StoreKit did not price is not sold here either.
  const comingSoon = !offered && shop.settled;
  const unpriced = (k: CompanionKind): boolean => {
    const product = COMPANION_PRODUCTS[k];
    return shop.shown && !!product && !owns(k) && !shop.prices[product];
  };
  const previewed = (k: CompanionKind): boolean =>
    (comingSoon && !!COMPANION_PRODUCTS[k] && !owns(k)) || unpriced(k);
  const available = (k: CompanionKind): boolean =>
    previewed(k) || (entriesOf(k).length > 0 && (owns(k) || offered));
  const selected = picked !== null && available(picked) ? picked : worn.kind;
  const selectedPreview = previewed(selected);
  const kindShown = selectedPreview ? null : selected;
  const buyLine = useBuyLine(selectedPreview || owns(selected) ? undefined : COMPANION_PRODUCTS[selected]);

  // The colour shown on the stage. Selecting a character shows its first new
  // colour, else the one in use or its first. Until the player taps a colour
  // it follows the look in use (of that character) and moves to a colour of
  // it a refresh brings as new; a tap holds it through any refresh, and Use
  // hands it back to the look in use (so a failed Use shows the look put
  // back). A new viewer (another account, or a device account linked)
  // starts the stage again from their own looks.
  const manual = useRef(false);
  const viewer = useRef(who);
  const wore = useRef(inUse);
  useEffect(() => {
    const changed = viewer.current !== who;
    viewer.current = who;
    const kind = kindShown;
    let next: string | null = null;
    if (changed) {
      manual.current = false;
      next = kind === null || parseLook(inUse).kind === kind ? inUse : `${kind}/${COMPANIONS[kind][0]}`;
    } else if (wore.current !== inUse && !manual.current && kind !== null && parseLook(inUse).kind === kind) {
      next = inUse;
    }
    wore.current = inUse;
    if (who !== null) {
      markLooksSeen(who, user?.looks, true);
      const now = newLooks(who, user?.looks);
      const same = visit.who === who;
      const before = same ? visit.ids : [];
      const added = now.filter((id) => !before.includes(id));
      if (!same || added.length) setVisit({ who, ids: [...before, ...added] });
      const mine = added.find((id) => parseLook(id).kind === kind);
      if (mine && !manual.current) next = mine;
    } else if (visit.who !== null) {
      setVisit({ who: null, ids: [] });
    }
    if (next !== null) setShown(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [who, inUse, user?.looks]);

  // the counts that unlock a colour move with play: read them again on
  // every open and every return to the app
  useEffect(() => {
    void refreshAccount();
    const back = () => { if (document.visibilityState === "visible") void refreshAccount(); };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, []);

  const show = (entry: LookEntry) => {
    first.hush();
    manual.current = true;
    setShown(entry.id);
    if (fresh.includes(entry.id)) setVisit({ who, ids: fresh.filter((id) => id !== entry.id) });
    // a tap on the look in use is the latest choice, so an older tap's unlock read gives way
    if (user && entry.id === inUse) intend("look");
  };
  const use = (entry: LookEntry) => {
    if (entry.id === inUse) return;
    if (first.on) {
      // the stage stays on this look while who is viewing changes
      setPicked(parseLook(entry.id).kind);
      manual.current = false;
      first.use(entry.id, () => putInUse(entry));
      return;
    }
    if (!user) return;
    first.drop();
    manual.current = false;
    if (who !== null) markSeen(who, [entry.id], looks);
    putInUse(entry);
  };
  const putInUse = (entry: LookEntry) => {
    // a failure puts the confirmed look back on the account, and with it here
    equip(entry.id, entry.unlocked).then((ok) => { if (ok) telemetry.tap("look_use"); }, (err: unknown) => {
      showToast(err instanceof Error ? err.message : String(err));
    });
  };

  // Select a character into the stage, in place.
  const choose = (k: CompanionKind) => {
    buyLine.clear();
    first.hush();
    setPicked(k);
    if (!previewed(k)) {
      const list = entriesOf(k);
      const id = fresh.find((f) => parseLook(f).kind === k && list.some((e) => e.id === f && e.unlocked))
        ?? (worn.kind === k ? inUse : `${k}/${COMPANIONS[k][0]}`);
      const entry = list.find((e) => e.id === id) ?? list[0];
      if (entry) {
        manual.current = false;
        setShown(entry.id);
        // a tap on the look in use is the latest choice, so an older tap's unlock read gives way
        if (user && entry.id === inUse) intend("look");
      }
    }
  };
  // a link this viewer may not follow puts the one in use back on the stage
  const backToWorn = () => {
    buyLine.clear();
    setPicked(null);
    manual.current = false;
    setShown(inUse);
  };
  // The stage is above the grid on every layout: every tile tap brings it
  // back into view, the tile already selected included. The scroll waits for the
  // selection to commit (a Coming soon stage is shorter, and WebKit drops a
  // smooth scroll when the page shrinks under it), stops a fling first (a
  // scroll issued while the page still glides is lost), and once it should
  // have ended goes to the top at once if anything cut it short, unless the
  // player has put a finger down since.
  const [scrollUp, setScrollUp] = useState(0);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (scrollUp === 0 || !el || el.scrollTop <= 0) return;
    // a fling stops only once the page has drawn a frame that cannot scroll
    el.style.overflowY = "hidden";
    let frame = window.requestAnimationFrame(() => {
      frame = window.requestAnimationFrame(() => { el.style.overflowY = ""; });
    });
    const smooth = !prefersReducedMotion() && typeof el.scrollTo === "function";
    if (smooth) el.scrollTo({ top: 0, behavior: "smooth" });
    else el.scrollTop = 0;
    let touched = false;
    const touch = () => { touched = true; };
    el.addEventListener("touchstart", touch, { passive: true });
    el.addEventListener("wheel", touch, { passive: true });
    const done = window.setTimeout(() => { if (!touched && el.scrollTop > 0) el.scrollTop = 0; }, smooth ? SCROLL_UP_MS : 0);
    return () => {
      window.clearTimeout(done);
      window.cancelAnimationFrame(frame);
      el.style.overflowY = "";
      el.removeEventListener("touchstart", touch);
      el.removeEventListener("wheel", touch);
    };
  }, [scrollUp, scroller]);
  const select = (k: CompanionKind) => {
    telemetry.tap("collection_tile");
    if (k !== selected) setSwaps((n) => n + 1);
    setTaps((n) => n + 1);
    choose(k);
    setScrollUp((n) => n + 1);
  };

  // A link to a character or a board (`#/collection/<id>`) selects it and
  // leaves the plain address. While the account loads, or the store's check is out for a
  // store character, the address waits; one this viewer may not see puts
  // the one in use back on the stage.
  const item = useCollectionItem();
  const linked = isKind(item) ? item : null;
  const board = isBoard(item) ? item : null;
  const [boardPick, setBoardPick] = useState<string | null>(null);
  const waiting = (linked !== null || board !== null)
    && (account.status === "loading" || (linked !== null && !shop.settled && !!COMPANION_PRODUCTS[linked]));
  useEffect(() => {
    if (item === null || waiting) return;
    if (board !== null) { setBoardPick(board); setSection("boards"); }
    else if (linked !== null && available(linked)) choose(linked);
    else backToWorn();
    settleCollectionItem();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item, waiting]);

  // selecting a character sees its new colours; their marks stay for this visit
  useEffect(() => {
    if (who !== null && kindShown !== null) markSeen(who, fresh.filter((id) => parseLook(id).kind === kindShown), looks);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [who, visit, kindShown, user?.looks]);
  const unseen = who === null ? [] : newLooks(who, user?.looks);
  // the character on the stage has been seen: its tile drops "New" at once
  const hasNew = (k: CompanionKind) => k !== kindShown && unseen.some((id) => parseLook(id).kind === k);

  // the stage's view lasts the visit, whichever character is selected
  const [view, setView] = useStageView();
  let stage;
  if (selectedPreview) {
    const colour = COMPANIONS[selected][0];
    stage = (
      <div className="char-page">
        <Stage key={selected} kind={selected} colour={colour} size={stageSize(phone, short)} label={kindName(t, selected)} moves arrives={taps} view={view} />
        <ProfileCircle look={`${selected}/${colour}`} />
        <StatusLine name={kindName(t, selected)} how={t("home.comingSoon")} />
      </div>
    );
  } else {
    const kind = selected;
    const product = COMPANION_PRODUCTS[kind];
    const price = product && !owns(kind) && !buyLine.hidden ? (
      <BuyFoot product={product} shop={shop} onStatus={buyLine.say}
               onOwned={() => { setArrived(kind); setCheer((n) => n + 1); }} />
    ) : undefined;
    stage = (
      <CharacterPage key={kind} kind={kind} shown={shown} entries={entriesOf(kind)} inUse={inUse} user={user} phone={phone} short={short}
                     fresh={fresh} onShow={show} onUse={use} price={price} own={first.on}
                     status={first.failed === shown ? t("home.lookNotSaved") : buyLine.text} cheer={cheer} arrives={taps} view={view} />
    );
  }

  const yours = yoursOrder(COMPANION_KINDS.filter((k) => (FREE_KINDS as readonly string[]).includes(k) || owns(k)),
                           worn.kind, user?.recent_looks);
  const forSale = COMPANION_KINDS.filter((k) => COMPANION_PRODUCTS[k] && !owns(k) && entriesOf(k).length > 0 && !unpriced(k));
  const soon = comingSoon ? COMPANION_KINDS.filter((k) => COMPANION_PRODUCTS[k] && !owns(k))
    : COMPANION_KINDS.filter(unpriced);
  const getApp = !isNative() && user === null;
  const withBoards = boardsShown(account);
  const boards = withBoards && section === "boards";
  useOffer("companion", shop, boards ? null : { forSale: offered && forSale.length > 0, soon: soon.length > 0 });

  return (
    <LargeTitlePage className="coll-page" scroller={scroller} title={t("home.tabCollection")} phone={phone}
                   onRefresh={() => { reloadShopPrices(); return refreshAccount(); }}>
      {withBoards ? (
        <div className="coll-tabs">
          <Segmented label={t("home.tabCollection")} value={section} onChange={setSection}
                     options={[{ value: "companions", label: t("home.companions") }, { value: "boards", label: t("home.boards") }]} />
        </div>
      ) : null}
      {boards ? (
        <Suspense fallback={null}><BoardsSection user={user} shop={shop} start={boardPick} onPick={() => setScrollUp((n) => n + 1)} /></Suspense>
      ) : <div className="coll-companions">
      {/* the switch is outside the stage each tile swaps in, so it stays put */}
      <div className="coll-stage-host">
        <ViewSwitch view={view} onView={setView} />
        <div key={selected} className={swaps > 0 ? "coll-swap" : undefined}>{stage}</div>
      </div>
      <h2 className="coll-section">{t("home.yours")}</h2>
      <div className="coll-grid coll-yours">
        {yours.map((k) => (
          <Tile key={k} kind={k} colour={colourOf(k)} label={kindName(t, k)} worn={worn.kind === k} isNew={hasNew(k)}
                selected={selected === k} arrive={arrived === k} onArrived={() => setArrived(null)} onOpen={() => select(k)} />
        ))}
      </div>
      {soon.length > 0 ? (
        <>
          <h2 className="coll-section">{t("home.comingSoon")}</h2>
          <div className="coll-grid coll-soon">
            {soon.map((k) => (
              <Tile key={k} kind={k} colour={COMPANIONS[k][0]} label={kindName(t, k)} dim
                    selected={selected === k} onOpen={() => select(k)} />
            ))}
          </div>
        </>
      ) : null}
      {offered && forSale.length > 0 ? (
        <>
          <h2 className="coll-section">{t("home.moreCompanions")}</h2>
          <div className="coll-grid coll-more">
            {forSale.map((k) => (
              <Tile key={k} kind={k} colour={COMPANIONS[k][0]} label={kindName(t, k)} selected={selected === k}
                    sub={shop.prices[COMPANION_PRODUCTS[k]!] ?? ""} gold onOpen={() => select(k)} />
            ))}
          </div>
        </>
      ) : null}
      </div>}
      {/* Restore follows the storefront and the account, not StoreKit's prices */}
      {shop.restore ? (
        <>
          <ul className="grp coll-restore-row">
            <li><RestoreRow onStatus={setRestored} /></li>
          </ul>
          <p className="coll-status coll-grid-status" role="status"><Said text={restored} /></p>
        </>
      ) : getApp ? (
        <ul className="grp coll-restore-row">
          <li>
            <a className="grp-row coll-get-app" href={appStoreUrl("collection-web")}>
              <span className="grp-label">{t("home.getApp")}</span>
              <span className="grp-value chev" aria-hidden="true" />
            </a>
          </li>
        </ul>
      ) : null}
    </LargeTitlePage>
  );
}
