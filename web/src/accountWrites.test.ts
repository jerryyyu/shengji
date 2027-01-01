/// <reference types="node" />
// Every request of the page that changes something on a server, and why it is
// sent for the right account. One sent after an await takes a `Moment`, which
// only `AccountHold.now` gives, at that moment (`forAccount.ts`).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { expect, it } from "vitest";

const SRC = join(process.cwd(), "src");
const MOMENT = "takes a Moment";
const TAP = "sent in the tap itself";
const TURN = "a sign-in or sign-out, in its identity turn";
const NOBODY = "for no account";
const WRITES: Record<string, string> = {
  "auth.ts putLook": MOMENT,
  "auth.ts verifyPurchase": MOMENT,
  "auth.ts updateDisplayName": TAP,
  "auth.ts deleteAccount": TAP,
  "auth.ts loginWithGoogle": TURN,
  "auth.ts loginWithApple": TURN,
  "auth.ts logout": TURN,
  "auth.ts deviceAuth": TURN,
  "gift/moment.ts tellShown": "names the gift, which is one account's: the server refuses it for any other",
  "ratings/api.ts setVisibility": TAP,
  "replay/api.ts removeGame": TAP,
  "support/api.ts sendSupport": NOBODY,
  "nearbyLogUpload.ts": NOBODY,
  "watch/api.ts": NOBODY,
};

const sources = (dir: string): string[] => readdirSync(dir).flatMap((name) => {
  const path = join(dir, name);
  if (statSync(path).isDirectory()) return sources(path);
  return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
});

it("each request that writes is listed with what keeps it to its account, and those after an await take a Moment", () => {
  const found = new Set<string>();
  for (const path of sources(SRC)) {
    const file = relative(SRC, path).split(sep).join("/");
    const code = readFileSync(path, "utf8");
    for (const m of code.matchAll(/method: *"(?:POST|PUT|PATCH|DELETE)"/g)) {
      const head = [...code.slice(0, m.index).matchAll(/(?:async )?function (\w+)(?:<[^>]*>)?\(([^)]*)/g)].pop();
      const name = `${file} ${head?.[1]}`;
      const key = name in WRITES ? name : file;
      found.add(key in WRITES ? key : name);
      if (WRITES[key] === MOMENT) expect(head?.[2], name).toMatch(/^as: Moment\b/);
    }
  }
  expect([...found].sort()).toEqual(Object.keys(WRITES).sort());
});

it("Apple's payment sheet takes a Moment too", () => {
  expect(readFileSync(join(SRC, "store/storeKit.ts"), "utf8")).toMatch(/function storePurchase\(as: Moment,/);
});
