// Use before the first Play. In the iOS app, with the server's word
// (`device_use`), someone who has no account yet puts a free companion in use
// as the app's own account: the tap makes that account as the first Play does
// (`forOwnAccount`), then stores the look. Everywhere else a guest signs in to use one.
import { useRef, useState } from "react";
import { auth, useAuth } from "../auth";
import { accountToMake, forOwnAccount } from "../deviceAccount";

export interface FirstUse {
  /** The viewer's Use makes the app's own account. An account that could not
   *  be read may exist, so none is made over it. */
  on: boolean;
  /** The look tapped, shown in use while its account is being made. */
  look: string | null;
  /** The look a tap could not put in use: no account in time, and nothing changed. */
  failed: string | null;
  /** Make the account, then `put` the look in use on it. The latest tap wins. */
  use: (look: string, put: () => void) => void;
  /** Something else is on the stage: what was said of the last tap goes. */
  hush: () => void;
  /** Another look was chosen on the account: the tap still waiting goes too. */
  drop: () => void;
}

export function useFirstUse(): FirstUse {
  const account = useAuth();
  const [look, setLook] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const tap = useRef(0);
  const on = account.device_use === true && accountToMake(account);
  const begin = (next: string | null) => {
    setLook(next);
    setFailed(null);
    return ++tap.current;
  };
  return {
    on, look, failed,
    hush: () => setFailed(null),
    drop: () => { begin(null); },
    use: (next, put) => {
      const mine = begin(next);
      const latest = () => tap.current === mine;
      void forOwnAccount(() => { if (latest()) put(); }).then(({ sent }) => {
        if (!latest()) return;
        // whoever signed in meanwhile with Apple or Google did not tap this
        if (!sent && auth.state.user?.linked !== true) setFailed(next);
        setLook(null);
      });
    },
  };
}
