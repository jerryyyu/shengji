import type { ReactNode } from "react";
import { useLocale, useT } from "../i18n";
import { GUIDES_PATH as GUIDES } from "../site/links";

/** The site's header and footer around a ladder page, the same frame the
 *  guides and the rules draw from site/pages.ts: the mark goes home, the Bot
 *  ladder tab is lit (the way up), and Play is the page's one gold. */
export default function SiteFrame({ children, atTab = false, wide = false }: { children: ReactNode; atTab?: boolean; wide?: boolean }) {
  const t = useT();
  const locale = useLocale();
  const rules = locale === "en" ? "/rules" : "/rules/zh";
  return <>
    <header className="site-top">
      <a className="site-mark" href="/"><b lang={locale === "zh-Hant" ? "zh-Hant" : "zh-Hans"}>{t("common.mark")}</b><span>Sheng Ji</span></a>
      <a className="btn gold" href="/">{t("home.tabPlay")}</a>
      <nav className="topbar-tabs" aria-label={t("watch.sections")}>
        <a className="topbar-tab" href={GUIDES[locale]}>{t("watch.guides")}</a>
        <a className="topbar-tab" href={rules}>{t("watch.rules")}</a>
        <a className="topbar-tab on" href="/ladder" aria-current={atTab ? "page" : undefined}>{t("watch.ladder")}</a>
      </nav>
    </header>
    <main className={wide ? "site-col ladder wide" : "site-col ladder"}>
      {children}
      <footer className="site-foot">
        <nav aria-label={t("watch.pages")}>
          <a href="/">{t("home.tabPlay")}</a>
          <a href={GUIDES[locale]}>{t("watch.guides")}</a>
          <a href={rules}>{t("watch.rules")}</a>
          <a className="here" href="/ladder">{t("watch.ladder")}</a>
        </nav>
        <nav aria-label={t("watch.policies")}>
          <a href="/privacy">{t("me.info.privacy")}</a>
          <a href="/terms">{t("me.info.terms")}</a>
        </nav>
      </footer>
    </main>
  </>;
}
