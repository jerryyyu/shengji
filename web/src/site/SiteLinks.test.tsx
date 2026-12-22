// The website's links from the Play tab's How to play line (SiteLinks): the
// guides hub in the reader's language, the bot ladder only once announced,
// one enum tap each, and nothing in the iOS app.
import { act, type ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguageChoice } from "../i18n";
import { telemetry } from "../telemetry";
import SiteLinks from "./SiteLinks";

let host: HTMLElement;
let root: ReturnType<typeof createRoot> | null = null;

function unmount() {
  if (!root) return;
  const r = root;
  act(() => r.unmount());
  host.remove();
  root = null;
}

function render(el: ReactElement) {
  unmount();
  host = document.createElement("p");
  document.body.appendChild(host);
  root = createRoot(host);
  const r = root;
  act(() => r.render(el));
}

beforeEach(() => { (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(() => {
  unmount();
  setLanguageChoice("system");
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  vi.restoreAllMocks();
});

const links = () => [...host.querySelectorAll<HTMLAnchorElement>("a")].map((a) => [a.className, a.getAttribute("href"), a.textContent]);

describe("the website's site links", () => {
  it("link the English guides hub, in the same tab, and not the ladder before its announcement", () => {
    setLanguageChoice("en");
    render(<SiteLinks />);
    expect(links()).toEqual([["howto-link", "/guides", "Guides"]]);
    expect(host.querySelector("a")!.hasAttribute("target")).toBe(false);
    expect(host.querySelectorAll(".howto-sep")).toHaveLength(1);
  });

  it("in Chinese open that script's hub", () => {
    for (const [lang, href] of [["zh-Hans", "/zh/guides"], ["zh-Hant", "/zh-hant/guides"]] as const) {
      setLanguageChoice(lang);
      render(<SiteLinks />);
      expect(links()).toEqual([["howto-link", href, "攻略"]]);
    }
  });

  it("add Bot ladder once the ladder is announced", () => {
    setLanguageChoice("en");
    render(<SiteLinks ladder />);
    expect(links()).toEqual([["howto-link", "/guides", "Guides"], ["howto-link", "/ladder", "Bot ladder"]]);
  });

  it("count each tap as its own enum tap and send it before the page leaves", () => {
    const tap = vi.spyOn(telemetry, "tap").mockImplementation(() => {});
    const flush = vi.spyOn(telemetry, "flush").mockImplementation(() => {});
    render(<SiteLinks ladder />);
    const stay = (e: Event) => e.preventDefault();
    host.addEventListener("click", stay);
    for (const a of host.querySelectorAll<HTMLAnchorElement>("a")) act(() => a.click());
    expect(tap.mock.calls).toEqual([["guides_open"], ["ladder_open"]]);
    expect(flush).toHaveBeenCalledTimes(2);
  });

  it("show nothing in the iOS app", () => {
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true,
      registerPlugin: () => new Proxy({}, { get: () => () => Promise.resolve(undefined) }),
    };
    render(<SiteLinks ladder />);
    expect(host.innerHTML).toBe("");
  });
});
