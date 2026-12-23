import { deviceAccountsAvailable, useAuth } from "../auth";
import { playingRates } from "../deviceAccount";
import { fetchLeaderboard } from "../ratings/api";
import type { Leaderboard as Board, LeaderRow, Loaded } from "../ratings/api";
import { useCachedResource, useTabScroll, viewerScope } from "../home/session";
import { WIDE } from "../home/route";
import LargeTitlePage from "../home/LargeTitlePage";
import { useMediaQuery } from "../phoneLayout";
import { guestName } from "../guestName";
import { SkeletonRows } from "./GamesList";
import { useScreen } from "../telemetry";
import { useT } from "../i18n";
import { ownRing, ringOf } from "../boards/own";
import { SeatPortrait } from "../boards/SeatPortrait";
import { useCollection } from "../companion/feature";

/** A rating as read aloud: 1,042, with the thousands separator. */
export function ratingText(rating: number): string {
  return rating.toLocaleString("en-US");
}

/** A day streak shows from this many days on; one day is not yet a streak. */
export const STREAK_MIN = 2;

/** The day streak as a gold flame and the number, no words; nothing below
 *  ``STREAK_MIN`` or from an older server. The leaderboard rows and Me's
 *  header show the same server number. */
export function DayStreak({ n }: { n: number | undefined }) {
  return n !== undefined && n >= STREAK_MIN ? <span className="streak-chip">🔥{n}</span> : null;
}

/** One player. The top three's ranks sit on gold, silver and bronze discs.
 *  Your own ring is the board you have in use now; anyone else's, the server's word. */
export function Row({ row }: { row: LeaderRow }) {
  const t = useT();
  const top = row.rank !== null && row.rank <= 3;
  const companions = useCollection();
  const mine = ownRing(useAuth());
  return (
    <li className={`lb-row${row.you ? " me" : ""}`}>
      <span className={`lb-rank${top ? ` top medal-${row.rank}` : ""}`}>{row.rank ?? "—"}</span>
      {companions
        ? <SeatPortrait className="avatar avatar-sm avatar-portrait" look={row.look} ring={row.you ? mine : ringOf(row.ring)} size={28} still />
        : <span className="avatar avatar-sm" aria-hidden="true">{row.name.slice(0, 1).toUpperCase()}</span>}
      <span className="lb-name">
        <span className="lb-name-text" title={row.name}>{row.name}</span>
        {/* its own box, so a long name truncates before it */}
        {row.you ? <span className="lb-you">{t("me.board.you")}</span> : null}
        {row.provisional ? <span className="lb-new" title={t("me.board.newTitle")}>{t("me.board.new")}</span> : null}
        <DayStreak n={row.streak} />
      </span>
      <span className="lb-rating">{ratingText(row.rating)}</span>
    </li>
  );
}

/** The top players by rating. */
function Rows({ board }: { board: Board }) {
  return (
    <ul className="grp lb-list">
      {board.players.map((p, i) => <Row key={i} row={p} />)}
    </ul>
  );
}

/** Under the board for a guest whose rounds are not rated: one row that opens
 *  the identity sheet.
 *  What ranked play means is How to play's to say. */
function SignInToRank() {
  const t = useT();
  return (
    <ul className="grp lb-rated">
      <li>
        <button type="button" className="grp-row lb-signin" onClick={() => guestName.open("leaderboard_row")}>
          <span className="grp-label">{t("me.board.signIn")}</span>
          <span className="grp-value chev" />
        </button>
      </li>
    </ul>
  );
}

/** The Leaderboard tab: one board of every ranked player by rating.
 *  Guests read it too; the viewer's own row (or, for a website guest, the Sign in
 *  row) is pinned to the bottom when it is not among the rows shown. The
 *  last board shows at once while a fresh one loads. The board carries the
 *  viewer's own row, so it is cached per viewer and reloads when the viewer
 *  changes. */
export default function Leaderboard() {
  useScreen("leaderboard");
  const t = useT();
  const account = useAuth();
  const { value: res, reload } = useCachedResource<Loaded<Board>>(
    `${viewerScope(account)}:board`, fetchLeaderboard);
  const phone = !useMediaQuery(WIDE);
  const scroller = useTabScroll("leaderboard", res !== null);

  let body;
  let pinned = null;
  if (res === null) body = <SkeletonRows kind="board" rows={5} />;
  else if (!res.ok) {
    body = <p className="lobby-error" role="alert">{t(res.status ? "me.board.failed" : "me.noConnection")}</p>;
  } else {
    const { players, me } = res.data;
    const empty = players.length === 0;
    body = (
      <>
        <Rows board={res.data} />
        {empty ? <p className="lb-note">{t("me.board.emptyAll")}</p> : null}
      </>
    );
    if (me !== null && !players.some((p) => p.you)) {
      pinned = <ul className="grp lb-list"><Row row={me} /></ul>;
    }
  }
  // a guest's row follows the board, where it is seen at once, rather than
  // pinned to the screen's bottom; with sign-in out of reach the row stays
  // and the sheet shows its buttons unavailable, except in an app that makes its own account
  const signIn = !playingRates(account)
    && ((account.status === "out" && account.clientId) || (account.status === "error" && !deviceAccountsAvailable()))
    ? <SignInToRank /> : null;
  if (signIn) pinned = null;

  return (
    <LargeTitlePage className="lb-page" scroller={scroller} title={t("me.board.title")} phone={phone} onRefresh={reload}>
      {body}
      {signIn}
      {pinned ? <div className="lb-pin">{pinned}</div> : null}
    </LargeTitlePage>
  );
}
