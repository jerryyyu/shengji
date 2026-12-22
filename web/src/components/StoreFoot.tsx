import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth";
import { refreshAccount } from "../companion/writes";
import { guestName } from "../guestName";
import { useT } from "../i18n";
import type { MessageKey } from "../i18n";
import { buy, clearDelivery, isPayerToken, refusalMessage, restorePurchases, useDelivery, useSignInFirst } from "../store/shop";
import type { ShopState } from "../store/shop";

/** Restore purchases, a text row at the foot of the Collection. What the
 *  server then grants is what the page shows as owned. A device account is
 *  sent to sign in instead. */
export function RestoreRow({ onStatus }: { onStatus: (s: string) => void }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  // a second tap before the disabled state renders is the same restore
  const running = useRef(false);
  const signInFirst = useSignInFirst();
  return (
    <button type="button" className="grp-row coll-restore" disabled={busy}
            onClick={() => {
              if (signInFirst) {
                guestName.open("shop");
                return;
              }
              if (running.current) return;
              running.current = true;
              setBusy(true);
              onStatus("");
              restorePurchases()
                .catch((err: unknown) => {
                  const key = refusalMessage(err, "restore");
                  if (key) onStatus(t(key));
                  else guestName.open("shop");
                })
                .finally(() => { running.current = false; setBusy(false); });
            }}>
      {t("home.restorePurchases")}
    </button>
  );
}

/** What a received purchase's outcome says, if anything. */
function deliveryLine(delivery: ReturnType<typeof useDelivery>): MessageKey | null {
  if (!delivery) return null;
  return delivery.state === "received" ? "home.shopReceived" : refusalMessage(delivery.err, "buy");
}

/** What the stage's one status line says of buying `product` (undefined
 *  while nothing on sale is on the stage), and whether Buy is taken away.
 *  Buy's answer belongs to the product it was for, so a late one never
 *  reaches another stage. A purchase received while the server was out of
 *  reach is said from its delivery, which outlasts a tile change; one that
 *  needs a sign-in opens it. */
export function useBuyLine(product: string | null | undefined, owned: boolean): {
  text: string; hidden: boolean; say: (text: string, hide?: boolean) => void; clear: () => void;
} {
  const t = useT();
  const [bought, setBought] = useState<{ product: string; text: string; hide?: boolean | undefined } | null>(null);
  const delivery = useDelivery(product);
  useEffect(() => {
    if (product && delivery?.state === "refused" && refusalMessage(delivery.err, "buy") === null) {
      clearDelivery(product);
      guestName.open("shop");
    }
  }, [delivery, product]);
  const selling = !!product && !owned;
  const said = selling ? deliveryLine(delivery) : null;
  const mine = selling && bought?.product === product ? bought : null;
  return {
    text: said ? t(said) : mine?.text ?? "",
    hidden: !!mine?.hide || said === "home.shopReceived" || said === "home.shopHeldByOther",
    say: (text, hide) => { if (product) setBought({ product, text, hide }); },
    clear: () => setBought(null),
  };
}

/** A store character's (or board's) foot on its page, in the one button's place: Buy
 *  with StoreKit's price, Sign in to buy (the price shown above it) for the
 *  app's device account, or the price button held until the server has
 *  given the account its payer token. A purchase ends in `onOwned` (the
 *  character's cheer and its tile's move into Yours) and the success haptic;
 *  Ask to Buy and a refusal use the one status line (`onStatus`), whose
 *  `hide` takes Buy away when another account holds it, which no retry here
 *  can change. A purchase Apple charged for while the server could not be
 *  reached is said from its delivery instead (`useDelivery`). */
export function BuyFoot({ product, shop, onOwned, onStatus }: {
  product: string; shop: ShopState; onOwned: () => void; onStatus: (s: string, hide?: boolean) => void;
}) {
  const t = useT();
  const account = useAuth();
  const [busy, setBusy] = useState(false);
  // a second tap before the disabled state renders is the same purchase
  const running = useRef(false);
  const price = shop.prices[product];
  const signInFirst = useSignInFirst();
  const token = account.status === "in" && isPayerToken(account.user?.store_token);
  const tokenMissing = account.status === "in" && !signInFirst && !token;
  // an account shown the store without a payer token reads the account once more
  useEffect(() => { if (tokenMissing) void refreshAccount(); }, [tokenMissing]);

  if (signInFirst) {
    // the price stands above the button, never beside it in the button's row
    return (
      <>
        {price ? <p className="store-price">{price}</p> : null}
        <div className="coll-use-row">
          <button type="button" className="btn big coll-use gold" onClick={() => guestName.open("shop")}>
            {t("home.signInToBuy")}
          </button>
        </div>
      </>
    );
  }
  const purchase = () => {
    if (running.current || !token || !price) return;
    running.current = true;
    setBusy(true);
    onStatus("");
    buy(product)
      .then((outcome) => {
        if (outcome === "owned") onOwned();
        else if (outcome === "pending") onStatus(t("home.shopPending"));
      })
      .catch((err: unknown) => {
        const key = refusalMessage(err, "buy");
        // a received purchase is said from its delivery (`useDelivery`), which outlasts this foot
        if (key === "home.shopReceived") onStatus("");
        else if (key) onStatus(t(key), key === "home.shopHeldByOther");
        else guestName.open("shop");
      })
      .finally(() => { running.current = false; setBusy(false); });
  };
  return (
    <div className="coll-use-row">
      <button type="button" className="btn big coll-use gold" disabled={busy || !token || !price} onClick={purchase}>
        {price ? t("home.buyPrice", { price }) : t("common.loading")}
      </button>
    </div>
  );
}
