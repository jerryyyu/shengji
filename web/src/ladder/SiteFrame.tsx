import type { ReactNode } from "react";
import { useLocale, useT } from "../i18n";
import "./siteFrame.css";

export default function SiteFrame({ children, back = false }: { children: ReactNode; back?: boolean }) {
  const t = useT();
  const locale = useLocale();
  const guides = { en: "/guides", "zh-Hans": "/zh/guides", "zh-Hant": "/zh-hant/guides" }[locale];
  return <>
    <header className="ladder-site-top">
      {back ? <a href="/ladder">‹ {t("watch.ladder")}</a> : <a href="/">{t("home.shareTitle")}</a>}
      <a href="/">{t("home.tabPlay")}</a>
    </header>
    <div className="ladder-content">{children}</div>
    <footer className="ladder-site-bottom">
      <a href={locale === "en" ? "/rules" : "/rules/zh"}>{t("watch.rules")}</a>
      <a href={guides}>{t("watch.guides")}</a>
      <a href="/privacy">{t("me.info.privacy")}</a>
      <a href="/terms">{t("me.info.terms")}</a>
    </footer>
  </>;
}
