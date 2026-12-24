// What production answers, laid over the answers a suite fakes. TABLES=live: v235's settings (soon:all). TABLES=was: v234's.
// Only a faked answer that succeeds is touched, and an account a suite already shows the tables to is left as the suite wants it.
const mode = process.env.TABLES;
export const LIVE = !["live", "was"].includes(mode) ? null : `(() => { const live = ${mode === "live"}, SOLD = ["parlour", "newyear", "market", "koi"];
  const own = (p) => "com.jerryyu.shengji.board." + (p === "parlour" ? "winter" : p), real = window.fetch;
  window.fetch = async (...a) => { const r = await real(...a); const path = new URL(typeof a[0] === "string" ? a[0] : a[0].url ?? String(a[0]), location.href).pathname;
    if (!r.ok || !/^\\/api\\/(auth\\/config|me|me\\/look)$/.test(path)) return r;
    let v; try { v = await r.clone().json(); } catch { return r; }
    if (path === "/api/auth/config") v = { store: true, classic: true, sounds: true, ...(live ? { boards: true, boards_soon: SOLD } : {}), ...v };
    else if (v && v.features && live && !v.features.boards) { const soon = SOLD.filter((b) => !(v.products ?? []).includes(own(b))); v = { board: "classic", boards_soon: soon, ...v, features: { sounds: true, ...v.features, boards: true } }; }
    return new Response(JSON.stringify(v), { status: r.status, headers: { "content-type": "application/json" } }); }; })();`;
