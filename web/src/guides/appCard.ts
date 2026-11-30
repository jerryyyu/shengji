// The guides' one app call to action: an App Store-style row (the app icon,
// the app's name with its category, a Get pill) with one line under it and
// the search hint. Every App Store link on a guide page or hub is one of
// these; guides.test.ts fails on a store link anywhere else.
//
// The whole row is the link, so the tap target is the row. `ct` names the
// placement for App Analytics (appStore.ts).

import { appStoreUrl } from "../appStore.ts";
import { esc, type Lang } from "./cards.ts";

export const APP_NAME = "Sheng Ji – Play Tractor";

const T = {
  en: {
    category: "Games",
    get: "Get",
    line: "Play against bots or friends. Bots fill empty seats.",
    search: `Search ‘${APP_NAME}’ on the App Store`,
    label: `Get ${APP_NAME} on the App Store`,
  },
  zh: {
    category: "游戏",
    get: "获取",
    line: "和机器人或朋友一起打，空位由机器人补上。",
    search: `在 App Store 搜索“${APP_NAME}”`,
    label: `在 App Store 获取 ${APP_NAME}`,
  },
} as const;

export const APP_CARD_CSS = `
  .app-card { margin: 28px 0; }
  .app-row { box-sizing: border-box; display: flex; align-items: center; gap: 14px; max-width: 480px; padding: 10px 14px;
             border: 1px solid #e3e3e6; border-radius: 18px; background: #fff; box-shadow: 0 4px 14px rgba(0, 0, 0, .25);
             color: #111; text-decoration: none; }
  .app-row:focus-visible { outline: 2px solid #f2c14e; outline-offset: 3px; }
  .app-row img { flex: 0 0 auto; width: 56px; height: 56px; border-radius: 13px; }
  .app-n { flex: 1; min-width: 0; font: 700 16px/1.25 system-ui, -apple-system, "Segoe UI", sans-serif; color: #111; }
  .app-n small { display: block; margin-top: 2px; font-weight: 500; font-size: 14px; color: #6e6e73; }
  .app-get { flex: 0 0 auto; padding: 8px 18px; border-radius: 999px; background: #eef0f4; color: #0062cc;
             font: 800 16px/1 system-ui, -apple-system, "Segoe UI", sans-serif; }
  .app-card p { margin: 8px 0 0; font-size: 15px; }
  .app-card .app-s { margin-top: 2px; font-weight: 700; color: #e8ecf2; }
`;

/** The app card for one placement; `ct` is its campaign token. */
export function appCard(lang: Lang, ct: string): string {
  const t = T[lang];
  return `<aside class="app-card" data-cta="app">
<a class="app-row" href="${esc(appStoreUrl(ct))}" aria-label="${esc(t.label)}"><img src="/apple-touch-icon.png" width="56" height="56" alt="">`
    + `<span class="app-n">${esc(APP_NAME)}<small>${t.category}</small></span><span class="app-get" aria-hidden="true">${t.get}</span></a>
<p>${esc(t.line)}</p>
<p class="app-s">${esc(t.search)}</p>
</aside>`;
}
