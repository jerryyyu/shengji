import { useEffect, useState } from "react";
import { appStoreUrl } from "../appStore";
import { putOff, putOffNow, updateAsk } from "../appUpdate";
import { useAuth } from "../auth";
import { useT } from "../i18n";
import { isNative } from "../native";
import { telemetry } from "../telemetry";
import { modalOpen } from "../useCalmMoment";
import { getSavedRoom } from "../ws";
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
 *  `idle`: Play, online, with no table, queue or join. */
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

/** The Play tab has settled before the card rises: a link's code and a saved
 *  seat are looked up as the page opens. */
export const NEEDED_DELAY_MS = 800;

/** Mounted once by App: the app is too old to work. The confirm sheet's card
 *  with one button and no way past it. It waits for `calm` (App: Play, online,
 *  with no table, queue or join), for a seat this device is asking back, and
 *  for any sheet already open. */
export function UpdateNeeded({ calm }: { calm: boolean }) {
  const t = useT();
  const found = useAsk();
  const due = calm && found?.ask === "needed";
  const [up, setUp] = useState(false);
  useEffect(() => {
    setUp(false);
    if (!due) return;
    const timer = setInterval(() => { if (getSavedRoom() === null && !modalOpen()) setUp(true); }, NEEDED_DELAY_MS);
    return () => clearInterval(timer);
  }, [due]);
  if (!due || !up) return null;
  return (
    <ConfirmSheet title={t("home.updateNeeded")} cancel={null} confirm={t("home.update")} place="card"
                  onConfirm={() => { counted(); window.location.assign(appStoreUrl("app-update")); }} onCancel={() => {}} />
  );
}
