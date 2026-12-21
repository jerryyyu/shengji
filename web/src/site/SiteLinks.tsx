import { locale, useT } from "../i18n";
import { isNative } from "../native";
import { telemetry } from "../telemetry";
import { GUIDES_PATH, LADDER_ON_HOME } from "./links";

/** A tap on a link that leaves the page: sent before the page goes. */
function tap(id: "guides_open" | "ladder_open") {
  telemetry.tap(id);
  telemetry.flush();
}

/** The website's links from the Play tab's How to play line to its own
 *  pages: the guides in the reader's language, and the bot ladder once it is
 *  announced. The iOS app shows neither, since both leave the app. */
export default function SiteLinks({ ladder = LADDER_ON_HOME }: { ladder?: boolean }) {
  const t = useT();
  if (isNative()) return null;
  return (
    <>
      <span className="howto-sep" aria-hidden="true">·</span>
      <a className="howto-link" href={GUIDES_PATH[locale()]} onClick={() => tap("guides_open")}>{t("watch.guides")}</a>
      {ladder ? (
        <>
          <span className="howto-sep" aria-hidden="true">·</span>
          <a className="howto-link" href="/ladder" onClick={() => tap("ladder_open")}>{t("watch.ladder")}</a>
        </>
      ) : null}
    </>
  );
}
