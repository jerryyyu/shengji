import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("./ws", () => ({ conn: { onlineTransportId: null, reconnect: () => {}, send: () => true } }));

import { auth, identityTurn, putLook } from "./auth";
import type { AuthUser } from "./auth";
import { holdAccount } from "./forAccount";
import type { AccountHold, Moment } from "./forAccount";

const user = (email: string): AuthUser => ({ name: "A", email, picture: null, display_name: null, name_shown: "A" });
const sends = (hold: AccountHold) => hold.now(() => "x").sent;
beforeEach(() => auth.reset());
afterEach(() => auth.reset());

it("sends for one account in one session, as it is now", () => {
  auth.signedIn(user(""));
  const hold = holdAccount();
  auth.updated({ ...user(""), look: "bun/plain" });
  expect(hold.now((as) => as.user.look)).toEqual({ sent: true, value: "bun/plain" });
});

it.each([
  ["another account", () => auth.signedIn(user("ann@x"))],
  ["another account with no email either, as two of the app's own are", () => auth.signedIn(user(""))],
  ["a sign-out", () => auth.deleted()],
])("sends nothing after %s, then or later", (_what, change) => {
  auth.signedIn(user(""));
  const hold = holdAccount();
  change();
  expect(sends(hold)).toBe(false);
  auth.signedIn(user(""));
  expect(sends(hold)).toBe(false);
});

it("sends nothing while an identity change is under way, whose cookie may be here before its answer is", async () => {
  auth.signedIn(user(""));
  const hold = holdAccount();
  let end: () => void = () => {};
  const turn = identityTurn(() => new Promise<void>((r) => { end = r; }));
  await Promise.resolve();
  expect(sends(hold)).toBe(false);
  end();
  await turn;
  await new Promise((r) => setTimeout(r));
  expect(sends(hold)).toBe(true);                         // it came to nothing: still the same account
});

it("never sends for someone signed out", () => {
  auth.state = { status: "out", clientId: "c", user: null };
  expect(sends(holdAccount())).toBe(false);
});

it("a moment kept past its send is over", async () => {
  auth.signedIn(user(""));
  let kept: Moment | null = null;
  holdAccount().now((as) => { kept = as; });
  await expect(putLook(kept as unknown as Moment, { look: "bun/plain" })).rejects.toThrow("moment has passed");
});

it("cannot be asked in place of sending, or gone round: neither compiles", () => {
  const misuse = (hold: AccountHold) => {
    // @ts-expect-error there is no yes or no to test
    if (hold()) return;
    // @ts-expect-error what writes for an account needs the moment `now` gives
    void putLook({ look: "bun/plain" });
    // @ts-expect-error which nothing else can make
    void putLook({ user: user("") }, { look: "bun/plain" });
  };
  expect(misuse).toBeTypeOf("function");
});
