import type { ReactNode } from "react";
import { useAuth } from "../auth";
import { guestName } from "../guestName";
import { openHowto } from "../howto/route";
import { useT } from "../i18n";
import { isNative } from "../native";
import SiteLinks from "../site/SiteLinks";
import { telemetry } from "../telemetry";
import { offlineGame } from "./offlineGame";

/** The Play tab's foot: one row of links, with the App Store badge under it
 *  on the website. `site`: a website guest's Sign in (the one identity
 *  sheet) leads the row and the site's own pages end it; the app has neither
 *  (its sign-in is on Me and behind the name chip). `offline`: the app's Play
 *  offline, a game that stays offline when the network comes back. */
export default function PlayFoot({ site, offline, children }: { site: boolean; offline: boolean; children: ReactNode }) {
  const t = useT();
  const account = useAuth();
  const sep = <span className="howto-sep" aria-hidden="true">·</span>;
  const signIn = site && !isNative() && account.status === "out" && !!account.clientId;
  return (
    <div className="play-foot">
      <p className="howto-entry">
        {signIn ? (
          <>
            <button type="button" className="howto-link play-signin" onClick={() => guestName.open("play_line")}>{t("home.signIn")}</button>
            {sep}
          </>
        ) : null}
        <button type="button" className="howto-link" onClick={() => { telemetry.tap("howto_open"); openHowto(); }}>{t("home.howto")}</button>
        {offline ? (
          <>
            {sep}
            <button type="button" className="howto-link" onClick={() => { telemetry.tap("play_bots"); offlineGame.startFromPlay(); }}>{t("home.playOffline")}</button>
          </>
        ) : null}
        {site ? <SiteLinks /> : null}
      </p>
      {children}
    </div>
  );
}
