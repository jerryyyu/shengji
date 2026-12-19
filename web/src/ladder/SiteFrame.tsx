import type { ReactNode } from "react";
import { useLocale, useT } from "../i18n";
import "./siteFrame.css";

export default function SiteFrame({ children }: { children: ReactNode }) {
  const t = useT();
  const locale = useLocale();
  const guides = { en: "/guides", "zh-Hans": "/zh/guides", "zh-Hant": "/zh-hant/guides" }[locale];
  return <>
    <header className="ladder-site-top">
      <a href="/">{t("home.shareTitle")}</a>
      <a href={guides}>{t("watch.guides")}</a>
    </header>
    <div className="ladder-content">{children}</div>
    <footer className="ladder-site-bottom">
      <a href="/support">{t("me.info.support")}</a>
      <a href="/privacy">{t("me.info.privacy")}</a>
      <a href="/terms">{t("me.info.terms")}</a>
    </footer>
  </>;
}
