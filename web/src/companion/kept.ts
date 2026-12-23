// A choice of the signed-in account's kept on the device, so a table the
// device serves itself (offline, nearby) shows it with no connection. In
// the app it lives in the native store as well: the hosted page and the
// bundled offline page are two origins with two localStorages, and the
// bundled page never loads the account. There an empty value is a
// confirmed sign-out, and no value at all is an install that has not
// stored one yet.
import { nativeStore } from "../i18n/locale";

/** How long the first render waits for the native store. */
export const KEPT_READ_MS = 400;

export interface Kept {
  /** The kept value on this origin; null for none, and while the native read
   *  is still out (the other origin may have signed out since). */
  value(): string | null;
  /** Nothing is kept here, and no native read is out that could bring one. */
  empty(): boolean;
  /** Keeps `value`, on this origin and in the native store. */
  remember(value: string): void;
  /** Drops it on both origins (the native value is left empty, which reads as signed out). */
  forget(): void;
  /** In the app, reads the native store into this origin before the first
   *  render (main.tsx waits on it for at most `waitMs`). A read that answers
   *  later is still applied when it does, unless `remember` or `forget` on
   *  this page came first. Null outside the app. */
  load(waitMs?: number): Promise<void> | null;
  /** Settles once the last write has reached the native store. */
  saved(): Promise<void>;
  /** Settles once the latest native read has answered, however late. */
  read(): Promise<void>;
  /** What the native store itself said to that read: a value, or null for none
   *  there. Undefined while it is out, and where there was no answer (no
   *  store, a refusal, one that cannot be read): that proves nothing. */
  heard(): string | null | undefined;
}

/** The choice kept under `key`; `clean` turns a stored value into one this client knows. */
export function keptChoice(key: string, clean: (raw: string) => string): Kept {
  let saving: Promise<void> = Promise.resolve();
  let reading = false;
  // bumped by every change on this page, so a native read that started
  // before one is not applied over it
  let identity = 0;
  let lastRead: Promise<void> = Promise.resolve();
  let said: string | null | undefined;

  const keepLocal = (value: string | null): void => {
    try {
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch {
      /* storage refused: nothing is kept */
    }
  };
  const keptLocal = (): string | null => {
    try {
      return localStorage.getItem(key) || null;
    } catch {
      return null;
    }
  };
  const writeNative = (value: string): void => {
    const write = nativeStore("set");
    if (!write) return;
    saving = write({ key, value }).then(() => undefined, () => undefined);
  };
  const supersede = (): void => {
    identity += 1;
    reading = false;
  };

  return {
    value: () => (reading ? null : keptLocal()),
    empty: () => !reading && keptLocal() === null,
    remember(value) {
      supersede();
      keepLocal(value);
      writeNative(value);
    },
    forget() {
      supersede();
      keepLocal(null);
      writeNative("");
    },
    load(waitMs = KEPT_READ_MS) {
      const read = nativeStore("get");
      if (!read) return null;
      const at = identity;
      reading = true;
      said = undefined;
      const done = read({ key }).then((r) => {
        if (identity !== at) return;
        reading = false;
        const stored = typeof r === "object" && r !== null && "value" in r ? r.value : undefined;
        if (typeof stored === "string") {
          said = clean(stored);
          keepLocal(stored ? said : null);
          return;
        }
        // an answer that cannot be read is no word that the store is empty: nothing is written over it
        if (stored !== null) return;
        said = null;
        // nothing stored natively yet: this origin's own kept value becomes the app's
        const local = keptLocal();
        if (local) writeNative(local);
      }, () => {
        // no native answer at all: this origin's copy is the only one
        if (identity === at) reading = false;
      });
      lastRead = done;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const late = new Promise<void>((resolve) => { timer = setTimeout(resolve, waitMs); });
      return Promise.race([done, late]).finally(() => clearTimeout(timer));
    },
    saved: () => saving,
    read: () => lastRead,
    heard: () => said,
  };
}
