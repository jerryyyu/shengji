// What the Collection's store reports to telemetry: what it lists for sale,
// and the steps of its buy button. Fixed words and whether it was a companion
// or a table; never which one, nor its price.
import { useEffect } from "react";
import { BOARD_PRODUCTS } from "../boards/registry";
import { telemetry } from "../telemetry";
import type { Offer, StoreItem, StoreStep } from "../telemetry";
import { useSignInFirst } from "./shop";
import type { BuyOutcome, ShopState } from "./shop";

const itemOf = (product: string): StoreItem => (BOARD_PRODUCTS.includes(product) ? "table" : "companion");

export const storeStep = (step: StoreStep, product: string): void => telemetry.store(step, itemOf(product));

/** What came of a Buy that did not fail; "none" is a purchase whose session changed under it. */
export const OUTCOME_STEP = { owned: "bought", cancelled: "cancelled", pending: "pending", none: "pending" } as const satisfies Record<BuyOutcome, StoreStep>;

/** The buy button of `product` is drawn: with its price, and with Sign in to buy.
 *  The website's, Get the app, has neither. */
export function useBuyShown(product: string, shop: ShopState, signInFirst: boolean): void {
  const price = !!shop.prices[product];
  const signIn = signInFirst && !shop.inApp;
  useEffect(() => { if (price) storeStep("price_shown", product); }, [product, price]);
  useEffect(() => { if (signIn) storeStep("sign_in_shown", product); }, [product, signIn]);
}

interface Listed { forSale: boolean; soon: boolean }

function offerOf(shop: ShopState, listed: Listed | null, signInFirst: boolean): Offer | null {
  if (!shop.settled || listed === null) return null;
  if (!listed.forSale) return listed.soon ? "soon" : null;
  if (shop.inApp) return "get_app";
  return signInFirst ? "sign_in" : "priced";
}

/** The Collection's list of `item`s is drawn (`listed`), with some for sale
 *  or some coming; nothing is said before the store has settled. */
export function useOffer(item: StoreItem, shop: ShopState, listed: Listed | null): void {
  const what = offerOf(shop, listed, useSignInFirst());
  useEffect(() => { if (what !== null) telemetry.offer(what, item); }, [what, item]);
}
