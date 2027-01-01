import { useEffect, useState } from "react";
import { appStoreUrl } from "../appStore";
import { putOff, putOffNow, updateAsk } from "../appUpdate";
import { useAuth } from "../auth";
import { useT } from "../i18n";
import { isNative } from "../native";
import { telemetry } from "../telemetry";
import { useCalmMoment } from "../useCalmMoment";
import ConfirmSheet from "./ConfirmSheet";

function useAsk() {
  const { app_update: update } = useAuth();
  const ask = updateAsk(update, isNative(), navigator.userAgent);
  return update && ask ? { to: update.to, ask } : null;
}

const counted = () => {
  telemetry.tap("app_update");
  telemetry.flush();
};

/** The version the Play tab's row offers and the row's ×, or null for no row.
 *  `idle`: online with nothing going on (App). */
export function useUpdateRow(idle: boolean): { to: string; later: () => void } | null {
  const found = useAsk();
  const [away, setAway] = useState(() => putOff(Date.now()));
  if (!idle || away || found?.ask !== "ready") return null;
  const later = () => {
    telemetry.tap("app_update_later");
    putOffNow(Date.now());
    setAway(true);
  };
  return { to: found.to, later };
}

/** One line under the Play tab's links. The app hands a link off its own site
 *  to iOS, which opens the App Store: every app version does. */
export function UpdateRow({ to, onLater }: { to: string; onLater: () => void }) {
  const t = useT();
  return (
    <div className="update-row">
      <span>{t("home.updateReady", { version: to })}</span>
      <a className="update-go" href={appStoreUrl("app-update")} onClick={counted}>{t("home.update")}</a>
      <button type="button" className="update-x" aria-label={t("home.updateLater")} onClick={onLater}>
        <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M2 2l10 10M12 2L2 12" /></svg>
      </button>
    </div>
  );
}

/** Sooner than the page's other asks (HEARD_DELAY_MS): this one goes first. */
export const NEEDED_DELAY_MS = 500;

/** Mounted once by App: the app is too old to work. The confirm sheet's card
 *  with one button and no way past it, up while Play is `calm` (App). */
export function UpdateNeeded({ calm }: { calm: boolean }) {
  const t = useT();
  const found = useAsk();
  const due = calm && found?.ask === "needed";
  const [up, setUp] = useState(false);
  useCalmMoment(due, NEEDED_DELAY_MS, () => { setUp(true); return true; });
  useEffect(() => { if (!due) setUp(false); }, [due]);
  if (!due || !up) return null;
  return (
    <ConfirmSheet title={t("home.updateNeeded")} cancel={null} confirm={t("home.update")} place="card"
                  onConfirm={() => { counted(); window.location.assign(appStoreUrl("app-update")); }} onCancel={() => {}} />
  );
}
