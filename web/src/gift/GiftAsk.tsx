import { Suspense, useEffect, useRef } from "react";
import { auth, useAuth } from "../auth";
import { refreshAccount } from "../companion/writes";
import { useHeardOpen } from "../heardFrom";
import { viewerScope } from "../home/session";
import { optional } from "../optional";
import { reviewPrompt } from "../reviewPrompt";
import { modalOpen, useCalmMoment } from "../useCalmMoment";
import { closeGift, momentCome, passMoment, shownHere, showGift, tellShown, useGiftShowing } from "./moment";

// loaded only when a gift is shown
const GiftSheet = optional(() => import("./GiftSheet"));

/** How long the Play tab stays calm before the gift rises over it: after the
 *  install-source ask's own delay (HEARD_DELAY_MS), which goes first. */
export const GIFT_DELAY_MS = 1200;

/** Whether the gift and its pictures are here to be drawn: one that did not arrive whole is kept for later. */
const ready = (): Promise<boolean> => Promise.all([import("./GiftSheet"), import("./pictures")]).then(([, p]) => p.loadPictures(), () => false);

/** Whether a gift waits for this viewer that this device has not shown. */
function useWaiting(): boolean {
  const account = useAuth();
  const gift = account.status === "in" ? account.user?.gift_id : undefined;
  const scope = viewerScope(account);
  const shown = gift !== undefined && shownHere(gift);
  // each session of theirs says it again until the server has heard
  useEffect(() => { if (gift && shown) void tellShown(gift); }, [gift, shown, scope]);
  return gift !== undefined && !shown;
}

/** Mounted once by App: shows the gift at its moment (moment.ts), and draws
 *  it while shown. `calm` is the Play tab with no table, queue or link ask. */
export function GiftAsk({ calm }: { calm: boolean }) {
  const showing = useGiftShowing();
  const waits = useWaiting();
  const asked = useHeardOpen();
  useEffect(() => { if (asked) passMoment(); }, [asked]);
  const stillCalm = useRef(calm);
  stillCalm.current = calm;
  useCalmMoment(calm && waits && momentCome(), GIFT_DELAY_MS, () => {
    if (!waits || !momentCome() || reviewPrompt.requestedThisPage()) return true;
    const scope = viewerScope(auth.state);
    // another device may have shown it since this page read the account
    void Promise.all([ready(), refreshAccount()]).then(([here, now]) => {
      if (here && now?.gift_id && scope === viewerScope(auth.state) && stillCalm.current && !modalOpen()) showGift(now, now.gift_id);
    });
    return true;
  });
  return showing ? <Suspense fallback={null}><GiftSheet key={showing.scope} name={showing.name} onClose={closeGift} /></Suspense> : null;
}
