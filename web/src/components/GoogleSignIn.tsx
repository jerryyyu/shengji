import { useEffect, useRef, useState, type CSSProperties } from "react";
import {
  AccountExists, auth, identityTurn, isUnlinkedDevice, loadGis, loginWithApple, loginWithGoogle, newNonce, sha256Hex,
} from "../auth";
import type { AppleLogin, AuthUser } from "../auth";
import { isNative } from "../native";
import {
  nativeAppleCredential, nativeAppleReady, nativeGoogleAvailable, nativeGoogleCredential, SignInCancelled,
} from "../nativeAuth";
import { telemetry, type DeviceStep, type Provider, type SigninWhy } from "../telemetry";
import { SignInError } from "../refusal";
import ConfirmSheet from "./ConfirmSheet";
import { isZh, locale, useT } from "../i18n";

/** The fixed word for a failed sign-in, never its message. */
const whyFailed = (e: unknown): SigninWhy => (e instanceof SignInError ? e.why : "other");

/** GIS's own button wording ("Sign in with Google"), drawn by Google. */
const GIS_WORDING = "signin_with";

/** The "Sign in with Google" button. Rendered only when the server advertised
 *  a client id. On the website it is the official GIS button, whose script is
 *  fetched the first time this mounts; in the iOS app, where Google refuses
 *  that button, it is a native sign-in through the shell, with "Sign in with
 *  Apple" above it when the shell supports it. The website has no Apple
 *  button: the server accepts Apple tokens issued to the app only. */
export default function GoogleSignIn({ clientId }: { clientId: string }) {
  if (isNative()) return <NativeGoogleSignIn clientId={clientId} />;
  return <WebGoogleSignIn clientId={clientId} />;
}

/** The sign-in buttons while the server cannot be reached: in place and
 *  greyed, with the reason under them, so the card does not vanish. */
export function SignInUnavailable() {
  const t = useT();
  return (
    <div className="google-signin signin-unavailable" data-testid="signin-unavailable">
      <button type="button" className="btn signin-offline-btn" disabled>{t("home.signInGoogle")}</button>
      <p className="signin-upsell">{t("home.cantReachServer")}</p>
    </div>
  );
}

function WebGoogleSignIn({ clientId }: { clientId: string }) {
  const slot = useRef<HTMLDivElement | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const nonce = newNonce();
    loadGis()
      .then((gis) => {
        if (cancelled || !slot.current) return;
        gis.initialize({
          client_id: clientId,
          nonce,
          ux_mode: "popup",
          itp_support: true,
          callback: ({ credential }) => {
            loginWithGoogle(credential, nonce)
              .then((user) => {
                telemetry.signin("done", "google");
                auth.signedIn(user);
              })
              .catch((e: Error) => {
                telemetry.signin("error", "google", whyFailed(e));
                setError(e.message);
              });
          },
        });
        slot.current.replaceChildren();
        // Full width of the lobby column, as the other buttons are; GIS caps the width at 400px.
        const width = Math.min(400, Math.max(200, Math.round(slot.current.getBoundingClientRect().width)));
        gis.renderButton(slot.current, {
          theme: "filled_black", size: "large", shape: "pill", text: GIS_WORDING, logo_alignment: "center", width,
          // Google draws the button in the page's language when told; English is left to its default
          ...(isZh() ? { locale: locale() === "zh-Hant" ? "zh_TW" : "zh_CN" } : {}),
        });
      })
      .catch((e: Error) => {
        if (!cancelled) setError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [clientId]);

  return (
    <div className="google-signin">
      <div ref={slot} className="google-signin-slot" data-testid="google-signin" />
      {error ? <div className="lobby-error">{error}</div> : null}
    </div>
  );
}

// Google's dark "filled_black" pill, matching the website's GIS button.
const NATIVE_BUTTON: CSSProperties = {
  display: "flex", alignItems: "center", justifyContent: "center", gap: 10,
  width: "100%", maxWidth: 400, minHeight: 44, padding: "0 16px",
  borderRadius: 999, border: "1px solid #8e918f", background: "#131314", color: "#e3e3e3",
  font: "500 15px/1 Roboto, system-ui, -apple-system, sans-serif", cursor: "pointer",
};

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

// Apple's black "Sign in with Apple" button, in the Google button's pill and
// outline so the two read as equals on the charcoal felt.
const APPLE_BUTTON: CSSProperties = {
  ...NATIVE_BUTTON, gap: 8, background: "#000", color: "#fff",
  font: "500 16px/1 -apple-system, system-ui, sans-serif",
};

function AppleMark() {
  return (
    <svg width="16" height="19" viewBox="0 0 814 1000" aria-hidden="true" fill="currentColor">
      <path d="M788.1 340.9c-5.8 4.5-108.2 62.2-108.2 190.5 0 148.4 130.3 200.9 134.2 202.2-.6 3.2-20.7 71.9-68.7 141.9-42.8 61.6-87.5 123.1-155.5 123.1s-85.5-39.5-164-39.5c-76.5 0-103.7 40.8-165.9 40.8s-105.6-57-155.5-127C46.7 790.7 0 663 0 541.8c0-194.4 126.4-297.5 250.8-297.5 66.1 0 121.2 43.4 162.7 43.4 39.5 0 101.1-46 176.3-46 28.5 0 130.9 2.6 198.3 99.2zm-234-181.5c31.1-36.9 53.1-88.1 53.1-139.3 0-7.1-.6-14.3-1.9-20.1-50.6 1.9-110.8 33.7-147.1 75.8-28.5 32.4-55.1 83.6-55.1 135.5 0 7.8 1.3 15.6 1.9 18.1 3.2.6 8.4 1.3 13.6 1.3 45.4 0 102.5-30.4 135.5-71.3z" />
    </svg>
  );
}

/** The app's sign-in, in the turn every sign-in path shares: the request,
 *  the session cookie its answer sets, this page's state and the socket
 *  replacement, before any other sign-in (the device's own) starts. Its
 *  telemetry (`done`, and `device` when the app's own account linked or gave
 *  way) is sent before the socket is replaced, so it goes on the old one. */
function signInTurn(login: () => Promise<AuthUser>, provider: Provider, device?: DeviceStep): Promise<void> {
  return identityTurn(async () => {
    const user = await login();
    telemetry.signin("done", provider);
    if (device) telemetry.deviceAccount(device);
    auth.signedIn(user);
  });
}

/** How a provider sign-in that did not finish is counted: a dismissed sheet,
 *  the switch confirm, or a refusal. */
function signInFailed(e: unknown, provider: Provider): void {
  if (e instanceof SignInCancelled) telemetry.signin("closed", provider);
  else if (e instanceof AccountExists) telemetry.deviceAccount("conflict_shown");
  else telemetry.signin("error", provider, whyFailed(e));
}

/** A sign-in from the app's own account whose identity already has an
 *  account: the holder's name, and the same sign-in with `confirm`. */
interface Conflict {
  holder: string;
  provider: Provider;
  confirm: () => Promise<AuthUser>;
}

/** The app's sign-in: Google's native sheet hands back an ID token, which is
 *  posted to the same endpoint as the website's credential; Apple's sheet
 *  hands back an identity token and an authorization code for the Apple
 *  endpoint. An app build without the plugin gets a note instead of buttons
 *  that cannot work. When the app's own account signs in with an identity
 *  that already has an account, the one confirm asks before that account
 *  replaces this device's, and Switch repeats the sign-in with `confirm`. */
function NativeGoogleSignIn({ clientId }: { clientId: string }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [apple, setApple] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const ask = (e: unknown, provider: Provider, confirm: () => Promise<AuthUser>): boolean => {
    if (!(e instanceof AccountExists)) return false;
    signInFailed(e, provider);
    setSwitchError(null);
    setConflict({ holder: e.holder, provider, confirm });
    return true;
  };

  const doSwitch = () => {
    if (!conflict) return;
    setSwitching(true);
    setSwitchError(null);
    signInTurn(conflict.confirm, conflict.provider, "switched")
      .then(() => setConflict(null))
      .catch((e: Error) => {
        signInFailed(e, conflict.provider);
        setSwitchError(e.message);
      })
      .finally(() => setSwitching(false));
  };

  useEffect(() => {
    let cancelled = false;
    void nativeAppleReady().then((ready) => {
      if (!cancelled) setApple(ready);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!nativeGoogleAvailable()) {
    return (
      <div className="google-signin">
        <p className="signin-upsell" data-testid="google-signin-unavailable">
          {t("home.updateToSignIn")}
        </p>
      </div>
    );
  }

  const signIn = async () => {
    setBusy(true);
    setError(null);
    const nonce = newNonce();
    telemetry.signin("provider_tap", "google");
    const linking = isUnlinkedDevice(auth.state?.user) ? "linked" : undefined;
    try {
      const credential = await nativeGoogleCredential(clientId, nonce);
      try {
        await signInTurn(() => loginWithGoogle(credential, nonce), "google", linking);
      } catch (e) {
        if (!ask(e, "google", () => loginWithGoogle(credential, nonce, true))) throw e;
      }
    } catch (e) {
      signInFailed(e, "google");
      if (!(e instanceof SignInCancelled)) setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const signInWithApple = async () => {
    setBusy(true);
    setError(null);
    const nonce = newNonce();
    telemetry.signin("provider_tap", "apple");
    const linking = isUnlinkedDevice(auth.state?.user) ? "linked" : undefined;
    try {
      const cred = await nativeAppleCredential(await sha256Hex(nonce));
      const login: AppleLogin = {
        identityToken: cred.identityToken,
        nonce,
        authorizationCode: cred.authorizationCode,
        givenName: cred.givenName,
        familyName: cred.familyName,
      };
      try {
        await signInTurn(() => loginWithApple(login), "apple", linking);
      } catch (e) {
        if (!ask(e, "apple", () => loginWithApple(login, true))) throw e;
      }
    } catch (e) {
      signInFailed(e, "apple");
      if (!(e instanceof SignInCancelled)) setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="google-signin">
      {apple ? (
        <button type="button" className="apple-signin-native" data-testid="apple-signin" style={APPLE_BUTTON}
                disabled={busy} onClick={() => void signInWithApple()}>
          <AppleMark />
          <span>{t("home.signInApple")}</span>
        </button>
      ) : null}
      <button type="button" className="google-signin-native" data-testid="google-signin" style={NATIVE_BUTTON}
              disabled={busy} onClick={() => void signIn()}>
        <GoogleMark />
        <span>{t("home.signInGoogle")}</span>
      </button>
      {error ? <div className="lobby-error">{error}</div> : null}
      {conflict ? (
        <ConfirmSheet title={t("home.switchTitle", { name: conflict.holder })} line={t("home.switchLine")}
                      cancel={t("common.cancel")} confirm={t("home.switchConfirm")} place="card" busy={switching} error={switchError}
                      className="switch-account-confirm" confirmClass="switch-account-yes"
                      onConfirm={doSwitch} onCancel={() => { setConflict(null); setSwitchError(null); }} />
      ) : null}
    </div>
  );
}
