// The settings reach the page: signed out and signed in, Collection > Tables shows Classic and four coming (TABLES=live), or no Tables at all (TABLES=was).
import { base, fakeSocketScript } from "./fake.mjs"; import { launch, open } from "./lib.mjs";
void base; const b = await launch(); let bad = 0; const want = process.env.TABLES === "live" ? 4 : 0;
const me = { name: "Ann", email: "ann@x", picture: null, display_name: "Ann", name_shown: "Ann", linked: true, look: "bun/plain", companions: "individual", products: [], features: { collection: true } };
for (const user of [null, me]) for (const device of ["phone-port", "phone-land", "desktop"]) {
  const p = await open(b, device, { url: "#/collection/classic", fakeSocket: fakeSocketScript([]), setup: async (page) => {
    await page.route("**/api/**", (r) => r.fulfill({ status: 404, json: { detail: "none" } })); await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "cid", collection: true } })); if (user) await page.route("**/api/me", (r) => r.fulfill({ json: user })); } });
  await p.waitForTimeout(3000); const text = await p.evaluate(() => document.body.innerText); const n = (text.match(/Coming soon/g) ?? []).length, money = /\$\s?\d|\bBuy\b/.test(text), shown = /Winter Pines/.test(text);
  const ok = want ? n >= 4 && !money && shown : !shown; bad += !ok; console.log(ok ? "ok  " : "FAIL", process.env.TABLES, user ? "signed in" : "signed out", device, "coming", n, "a price or Buy", money, "errors", p.qa.errors.join("|")); await p.context().close(); }
await b.close(); process.exit(bad ? 1 : 0);
