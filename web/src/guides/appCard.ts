// The guides' one app call to action: an App Store-style row (the app icon,
// the app's name with its category, a Get pill) with one line under it.
// Every App Store link on a guide page or hub is one of these; guides.test.ts
// fails on a store link anywhere else.
//
// The whole row is the link, so the tap target is the row. `ct` names the
// placement for App Analytics (appStore.ts).

import { appStoreUrl } from "../appStore.ts";
import { esc, type Lang } from "./cards.ts";
import { TOK } from "../tokens.ts";

export const APP_NAME = "Sheng Ji – Play Tractor";

const T = {
  en: {
    category: "Games",
    get: "Get",
    line: "Play against bots or friends. Bots fill empty seats.",
    label: `Get ${APP_NAME} on the App Store`,
  },
  zh: {
    category: "游戏",
    get: "获取",
    line: "约朋友打，或者跟机器人练；三缺一，机器人补位。",
    label: `在 App Store 获取 ${APP_NAME}`,
  },
  hant: {
    category: "遊戲",
    get: "取得",
    line: "約朋友打，或者跟機器人練；三缺一，機器人補位。",
    label: `在 App Store 取得 ${APP_NAME}`,
  },
} as const;

export const APP_CARD_CSS = `
  .app-card { margin: 28px 0; }
  .app-row { box-sizing: border-box; display: flex; align-items: center; gap: 14px; max-width: 480px; padding: 10px 14px;
             border: 1px solid ${TOK.appcardEdge}; border-radius: 18px; background: ${TOK.appcardFace}; box-shadow: ${TOK.appcardShadow};
             color: ${TOK.appcardInk}; text-decoration: none; }
  .app-row:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 3px; }
  .app-row img { flex: 0 0 auto; width: 56px; height: 56px; border-radius: 13px; }
  .app-n { flex: 1; min-width: 0; font: 700 16px/1.25 system-ui, -apple-system, "Segoe UI", sans-serif; color: ${TOK.appcardInk}; }
  .app-n small { display: block; margin-top: 2px; font-weight: 500; font-size: 14px; color: ${TOK.appcardDim}; }
  .app-get { flex: 0 0 auto; padding: 8px 18px; border-radius: 999px; background: ${TOK.appcardGet}; color: ${TOK.appcardLink};
             font: 800 16px/1 system-ui, -apple-system, "Segoe UI", sans-serif; }
  .app-card p { margin: 8px 0 0; font-size: 15px; }
`;

/** The app card for one placement; `ct` is its campaign token. */
export function appCard(lang: Lang, ct: string): string {
  const t = T[lang];
  return `<aside class="app-card" data-cta="app">
<a class="app-row" href="${esc(appStoreUrl(ct))}" aria-label="${esc(t.label)}"><img src="/apple-touch-icon.png" width="56" height="56" alt="">`
    + `<span class="app-n">${esc(APP_NAME)}<small>${t.category}</small></span><span class="app-get" aria-hidden="true">${t.get}</span></a>
<p>${esc(t.line)}</p>
</aside>`;
}
