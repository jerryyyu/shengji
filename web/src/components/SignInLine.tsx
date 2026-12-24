import { isUnlinkedDevice, useAuth } from "../auth";
import { guestName } from "../guestName";
import { useT } from "../i18n";
import { useJustBought } from "../store/keep";

/** One quiet line that opens the sign-in sheet. */
function SignInLine({ text, onOpen }: { text: string; onOpen: () => void }) {
  return <button type="button" className="coll-signin-line" onClick={onOpen}>{text}</button>;
}

/** What a status line says. That another account has the purchases is, for
 *  someone who can sign in to it from here, the way there. */
export function Said({ text }: { text: string }) {
  const t = useT();
  const { status, user } = useAuth();
  const canSignIn = status === "out" || isUnlinkedDevice(user);
  return text && canSignIn && text === t("home.shopHeld") ? <SignInLine text={text} onOpen={() => guestName.open("shop")} /> : <>{text}</>;
}

/** Under Use, on the visit `product` was bought in, for the app's own account. */
export function KeepLine({ product }: { product: string | null | undefined }) {
  const t = useT();
  const just = useJustBought(product);
  return just ? <p className="coll-keep"><SignInLine text={t("home.keepIt")} onOpen={() => guestName.open("shop")} /></p> : null;
}
