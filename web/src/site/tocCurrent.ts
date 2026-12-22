// The script a page with a side contents list (`sideToc`) ends with: it marks
// the section being read. Plain ES5, inlined as written. Without it the list
// is plain links. Nothing in it animates, so reduced motion needs no case.

/** `pick` is the last section whose heading has passed `line`, -1 above the
 *  first and the last one at the page's end. A heading not drawn has a null top.
 *  A link followed keeps its mark until the page next scrolls, since a short
 *  section near the end cannot reach the line. */
export const TOC_JS = `(function () {
  function pick(tops, line, atEnd) {
    if (atEnd) return tops.length - 1;
    var at = -1;
    for (var i = 0; i < tops.length; i++) if (tops[i] !== null && tops[i] <= line) at = i;
    return at;
  }
  var nav = document.querySelector(".site-side"), root = document.documentElement;
  if (!nav || !window.requestAnimationFrame) return;
  var links = [].slice.call(nav.querySelectorAll("a"));
  var heads = links.map(function (a) { return document.getElementById(a.getAttribute("href").slice(1)); });
  var now = -1, held = -1, heldAt = 0, queued = false;
  function show(i) {
    if (i === now) return;
    if (now >= 0) links[now].removeAttribute("aria-current");
    now = i;
    if (i < 0) { nav.scrollTop = 0; return; }
    links[i].setAttribute("aria-current", "location");
    var a = links[i].getBoundingClientRect(), n = nav.getBoundingClientRect();
    if (a.top < n.top + 32) nav.scrollTop -= n.top + 32 - a.top;
    else if (a.bottom > n.bottom - 32) nav.scrollTop += a.bottom - n.bottom + 32;
  }
  function update() {
    queued = false;
    if (!nav.getClientRects().length) return;
    var y = window.pageYOffset;
    if (held >= 0 && Math.abs(y - heldAt) < 2) return show(held);
    held = -1;
    show(pick(heads.map(function (h) { return h && h.getClientRects().length ? h.getBoundingClientRect().top : null; }),
      84, y > 0 && y + window.innerHeight >= root.scrollHeight - 2));
  }
  function queue() { if (!queued) { queued = true; requestAnimationFrame(update); } }
  links.forEach(function (a, i) {
    a.addEventListener("click", function (e) {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      setTimeout(function () { held = i; heldAt = window.pageYOffset; queue(); }, 0);
    });
  });
  addEventListener("scroll", queue, { passive: true });
  addEventListener("resize", queue);
  addEventListener("load", queue);
  update();
})();`;

/** The script element for a page whose side list is `side`; none without one. */
export const tocScript = (side: string): string => side ? `<script>${TOC_JS}</script>\n` : "";
