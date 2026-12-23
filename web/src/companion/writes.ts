// The Collection's reads and writes of the account. Every choice of a
// field (the look, the companions mode, the board) takes the next generation of that
// field. A read started before a choice never overwrites that field; a
// write's answer shows only while its choice is still the latest, and
// becomes the confirmed value only if no later choice has been confirmed. A
// field has at most one write on the wire: a choice made while one is in
// flight waits, and only the latest waiting choice is sent after it, so the
// server ends at the last choice. All of it belongs to one session
// (`viewerScope`, which every sign-in, sign-out and switch changes); a
// session's answers never touch another's, and each write is sent through
// the session's `holdAccount`.
import { auth, fetchMe, putLook } from "../auth";
import { holdAccount } from "../forAccount";
import type { AccountHold } from "../forAccount";
import { t } from "../i18n";
import type { AuthUser } from "../auth";
import { onSessionChange, viewerScope } from "../home/session";
import { lookCatalogue } from "./look";
import type { CompanionMode } from "./look";

const FIELDS = ["look", "companions", "board"] as const;
type Field = (typeof FIELDS)[number];
type Value = string;

interface FieldState {
  /** The latest tap's token, taken before anything is read or sent; a tap
   *  on the colour already worn counts too. */
  intent: number;
  /** The latest choice's generation (0: none this session). */
  gen: number;
  /** The server's value, and the generation of the choice it confirmed;
   *  for the look, with the order of use the same answer carried. */
  confirmed: Confirmed | null;
  /** A write on the wire, by generation. */
  sending: number | null;
  /** The latest choice made while a write was on the wire. */
  waiting: { gen: number; value: Value; settle: Settle[] } | null;
}
type Confirmed = { gen: number; value: Value; recent?: string[] };
type Settle = { resolve: (ok: boolean) => void; reject: (err: unknown) => void };

let session: { scope: string; hold: AccountHold; fields: Record<Field, FieldState>; reads: number; applied: number } | null = null;

const scopeNow = () => viewerScope(auth.state);
const signedInUser = () => (auth.state.status === "in" ? auth.state.user : null);

function fields(): Record<Field, FieldState> {
  const scope = scopeNow();
  if (session?.scope !== scope) {
    if (session) settleSession(session.fields);
    const fresh = (): FieldState => ({ intent: 0, gen: 0, confirmed: null, sending: null, waiting: null });
    session = { scope, hold: holdAccount(), fields: { look: fresh(), companions: fresh(), board: fresh() }, reads: 0, applied: 0 };
  }
  return session.fields;
}

/** A session that ended: its waiting choices are never sent, and they
 *  resolve as overtaken. */
function settleSession(old: Record<Field, FieldState>): void {
  for (const field of FIELDS) {
    const waiting = old[field].waiting;
    old[field].waiting = null;
    for (const s of waiting?.settle ?? []) s.resolve(false);
  }
}

const busy = (st: FieldState) => st.sending !== null || st.waiting !== null;

// A session that ends settles its queue at once, whether or not the
// Collection is open to call in again.
onSessionChange(() => {
  if (!session) return;
  settleSession(session.fields);
  session = null;
});

/** A tap on `field`: the token a deferred step checks before it acts. */
export function intend(field: Field): number {
  return ++fields()[field].intent;
}

const valueOf = (user: AuthUser, field: Field): Value =>
  field === "companions" ? user.companions ?? "team" : user[field] ?? "";

/** `field` set to `value`, as the account holds it and as a write sends it. */
function fieldOf(field: Field, value: Value): { look?: string; board?: string; companions?: CompanionMode } {
  return field === "companions" ? { companions: value as CompanionMode } : { [field]: value };
}

/** `user`'s value of `field` as confirmed at `gen`: the look keeps its order of use with it. */
const confirmedOf = (user: AuthUser, field: Field, gen: number): Confirmed =>
  field === "look" && user.recent_looks ? { gen, value: valueOf(user, field), recent: user.recent_looks }
    : { gen, value: valueOf(user, field) };

function show(field: Field, value: Value, recent?: string[]): void {
  const now = signedInUser();
  if (!now) return;
  auth.updated({ ...now, ...fieldOf(field, value), ...(field === "look" && recent ? { recent_looks: recent } : {}) });
}

/** What a read that `field` outran leaves as it was: its value, and with the
 *  look its order of use. */
const heldOf = (now: AuthUser, field: Field): Partial<AuthUser> =>
  field === "look" ? { look: now.look, recent_looks: now.recent_looks } : { [field]: now[field] };

/** Read the account again: its counts and what they unlock. A read answers
 *  only if no later read has answered first. A field (the look with its
 *  order of use, `recent_looks`) takes the read's value
 *  only if it was not chosen since the read began and had no write on the
 *  wire or waiting at either end: the server may have answered the read
 *  before it took that write. */
export async function refreshAccount(): Promise<AuthUser | null> {
  if (!signedInUser()) return null;
  const f = fields();
  const scope = scopeNow();
  const own = session!;
  const n = ++own.reads;
  const started = { look: f.look.gen, companions: f.companions.gen, board: f.board.gen };
  const busyAtStart = { look: busy(f.look), companions: busy(f.companions), board: busy(f.board) };
  const user = await fetchMe().catch(() => null);
  const now = signedInUser();
  if (!user || !now || scopeNow() !== scope || n < own.applied) return null;
  own.applied = n;
  const next = { ...user };
  for (const field of FIELDS) {
    if (f[field].gen !== started[field] || busyAtStart[field] || busy(f[field])) {
      Object.assign(next, heldOf(now, field));
    } else if (f[field].confirmed === null || f[field].confirmed.gen <= f[field].gen) {
      f[field].confirmed = confirmedOf(user, field, f[field].gen);
    }
  }
  auth.updated(next);
  return next;
}

/** Show the account a purchase's verification answered with, if the session
 *  is still `scope`. The player's own choices (`FIELDS`) stay as they are,
 *  and a read begun before this answer is overtaken by it. */
export function takeGrant(user: AuthUser, scope: string): void {
  const now = signedInUser();
  if (!now || scopeNow() !== scope) return;
  fields();
  if (session) session.applied = ++session.reads;
  auth.updated(Object.assign({ ...user }, ...FIELDS.map((field) => heldOf(now, field))));
}

/** Send `value` for `field` now (nothing of the field is on the wire). */
function send(field: Field, gen: number, value: Value, scope: string, settle: Settle[]): void {
  const f = fields();
  f[field].sending = gen;
  if (f[field].confirmed === null) {
    const now = signedInUser();
    if (now) f[field].confirmed = confirmedOf(now, field, 0);
  }
  // a choice that waited, or one tapped as somebody signs in, is this session's or nobody's
  const put = session?.hold.now((as) => putLook(as, fieldOf(field, value)));
  (put?.sent ? put.value : Promise.reject(new Error(t("home.lookNotSaved")))).then(
    (user) => {
      if (scopeNow() !== scope) return finish(false, null);
      const st = fields()[field];
      if (!st.confirmed || gen >= st.confirmed.gen) st.confirmed = confirmedOf(user, field, gen);
      // the answer shows only while its choice is the latest; the order of use
      // goes with the look, so only the latest look's answer brings it
      if (st.gen === gen) show(field, valueOf(user, field), field === "look" ? user.recent_looks : undefined);
      finish(true, null);
    },
    (err: unknown) => {
      if (scopeNow() !== scope) return finish(false, null);
      const st = fields()[field];
      if (st.gen === gen && st.waiting === null) {
        // the confirmed look goes back with the order of use confirmed with it
        if (st.confirmed) show(field, st.confirmed.value, st.confirmed.recent);
        else show(field, valueOf(signedInUser() ?? ({} as AuthUser), field));
        return finish(false, err);
      }
      finish(false, null);
    },
  );
  function finish(ok: boolean, err: unknown) {
    for (const s of settle) {
      if (err) s.reject(err);
      else s.resolve(ok);
    }
    // a session that ended sends nothing more (`settleSession` resolved its waiting choice)
    if (scopeNow() !== scope) return;
    const st = fields()[field];
    st.sending = null;
    const next = st.waiting;
    st.waiting = null;
    if (next) send(field, next.gen, next.value, scope, next.settle);
  }
}

/** Choose `value` for `field`: shown at once, then stored. Resolves true when
 *  this choice reached the server, false when a later choice or another
 *  session overtook it; rejects when it failed and is still the latest. */
function choose(field: Field, value: Value, token: number = intend(field)): Promise<boolean> {
  if (!signedInUser()) return Promise.resolve(false);
  const f = fields();
  if (f[field].intent !== token) return Promise.resolve(false);
  const scope = scopeNow();
  if (f[field].confirmed === null) {
    const now = signedInUser();
    if (now) f[field].confirmed = confirmedOf(now, field, 0);
  }
  const gen = ++f[field].gen;
  show(field, value);
  return new Promise<boolean>((resolve, reject) => {
    const settle: Settle = { resolve, reject };
    if (f[field].sending === null) {
      send(field, gen, value, scope, [settle]);
      return;
    }
    // only the latest waiting choice is sent; one it replaces was overtaken
    for (const s of f[field].waiting?.settle ?? []) s.resolve(false);
    f[field].waiting = { gen, value, settle: [settle] };
  });
}

/** Equip `look`. A colour this client still shows locked is read again
 *  first, so one earned since the page opened is equipped at once; the read
 *  equips only if no later tap came meanwhile. Resolves false when it was
 *  not equipped (still locked, or overtaken). */
export async function equip(look: string, unlockedHere: boolean): Promise<boolean> {
  const token = intend("look");
  const scope = scopeNow();
  if (!unlockedHere) {
    const fresh = await refreshAccount();
    // a later tap (or another session) overtook this one while it read
    if (!fresh || scopeNow() !== scope || fields().look.intent !== token) return false;
    const entry = lookCatalogue({ rounds: fresh.rounds_played ?? 0, ranked_wins: fresh.ranked_wins ?? 0, ranked_games: fresh.ranked_games ?? 0 },
                                fresh.look ?? "", fresh.looks).find((e) => e.id === look);
    if (!entry?.unlocked) return false;
  }
  return choose("look", look, token);
}

/** Put `board`, one the account owns, in use (`choose`). */
export const putBoard = (board: string): Promise<boolean> => choose("board", board);

/** Show `mode` at once, then store it (`choose`). */
export async function writeMode(mode: CompanionMode): Promise<void> {
  await choose("companions", mode);
}
