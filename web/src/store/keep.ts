// What was bought on this visit to the Collection, for its one quiet line,
// "Sign in to keep it": the app's own account is known only to this device.
// Leaving the Collection, or another session, forgets it.
import { useSyncExternalStore } from "react";
import { isUnlinkedDevice, useAuth } from "../auth";

let bought: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();
const set = (next: ReadonlySet<string>) => {
  bought = next;
  listeners.forEach((f) => f());
};
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => { listeners.delete(f); };
};

/** A purchase of `product` was granted. */
export const noteBought = (product: string): void => set(new Set([...bought, product]));

export function forgetBought(): void {
  if (bought.size > 0) set(new Set());
}

/** Whether `product` was bought on this visit by the app's own account. */
export function useJustBought(product: string | null | undefined): boolean {
  const { user } = useAuth();
  const now = useSyncExternalStore(subscribe, () => bought);
  return !!product && now.has(product) && isUnlinkedDevice(user) && user?.products?.includes(product) === true;
}
