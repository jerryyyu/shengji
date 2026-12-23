// Sending something for the account that asked for it, and for no other. A tap
// can wait on the Keychain, a socket or Apple's sheet while a sign-in, a
// sign-out or a switch goes through; what it then sends would be somebody
// else's. So nothing here says whether the account is still the same: it runs
// what is to be sent, at that moment or not at all. What writes for an account
// (`putLook`, `verifyPurchase`, Apple's sheet) takes the `Moment` it is run
// with, which nothing else can make and which is over once `send` returns.
import { auth, identityChanging } from "./auth";
import type { AuthUser } from "./auth";
import { sessionWatch } from "./home/session";

/** The account something is being sent for, now. Kept past an await it throws. */
class Moment {
  #user: AuthUser | null;
  constructor(user: AuthUser) { this.#user = user; }
  get user(): AuthUser {
    if (!this.#user) throw new Error("this account's moment has passed");
    return this.#user;
  }
  static over(moment: Moment): void { moment.#user = null; }
}
export type { Moment };

/** What `now` came to: `value`, or nothing sent. */
export type Sent<T> = { sent: true; value: T } | { sent: false };

class AccountHold {
  #began = auth.state.status === "in";
  #changed = sessionWatch(() => auth.state);

  /** Runs `send` if the account signed in when this was made still is, in the
   *  same session, with no change of identity under way (whose answer changes
   *  the session cookie before this page hears of it). */
  now<T>(send: (as: Moment) => T): Sent<T> {
    const { status, user } = auth.state;
    if (!this.#began || status !== "in" || !user || this.#changed() || identityChanging()) return { sent: false };
    const moment = new Moment(user);
    try {
      return { sent: true, value: send(moment) };
    } finally {
      Moment.over(moment);
    }
  }
}
export type { AccountHold };

/** Holds the account signed in now, for what is sent later in its name. For
 *  someone signed out it sends nothing. */
export const holdAccount = (): AccountHold => new AccountHold();
