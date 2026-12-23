import { useEffect, useState } from "react";
import { useAuth } from "../auth";
import { guestName } from "../guestName";
import { viewerScope } from "../home/session";
import { useT } from "../i18n";
import type { MessageKey } from "../i18n";
import { clearDelivery, refusalMessage, useDelivery } from "./shop";

/** What no second Buy can change: Apple has charged, or another account holds it. */
export const NO_RETRY: ReadonlySet<MessageKey> = new Set<MessageKey>(["home.shopReceived", "home.shopHeldByOther", "home.shopHeld"]);

/** What a received purchase's outcome says, if anything. */
function deliveryLine(delivery: ReturnType<typeof useDelivery>): MessageKey | null {
  if (!delivery) return null;
  return delivery.state === "received" ? "home.shopReceived" : refusalMessage(delivery.err, "buy");
}

/** What the stage's one status line says of buying `product` (undefined
 *  while nothing on sale is on the stage), and whether Buy is taken away.
 *  Buy's answer belongs to the product and the session it was for (`say` keeps
 *  those of the tap, or `at`, the session of the account the tap made), so a late one never reaches another stage or session. A
 *  purchase received while the server was out of reach is said from its
 *  delivery, which outlasts a tile change; one that needs a sign-in opens it. */
export function useBuyLine(product: string | null | undefined): {
  text: string; hidden: boolean; say: (text: string, hide?: boolean, at?: string) => void; clear: () => void;
} {
  const t = useT();
  const [bought, setBought] = useState<{ product: string; session: string; text: string; hide?: boolean | undefined } | null>(null);
  const session = viewerScope(useAuth());
  const delivery = useDelivery(product);
  useEffect(() => {
    if (product && delivery?.state === "refused" && refusalMessage(delivery.err, "buy") === null) {
      clearDelivery(product);
      guestName.open("shop");
    }
  }, [delivery, product]);
  const said = deliveryLine(delivery);
  const mine = bought?.product === product && bought?.session === session ? bought : null;
  return {
    text: said ? t(said) : mine?.text ?? "",
    hidden: !!mine?.hide || (said !== null && NO_RETRY.has(said)),
    say: (text, hide, at = session) => { if (product) setBought({ product, session: at, text, hide }); },
    clear: () => setBought(null),
  };
}
