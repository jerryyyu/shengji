import { useLocale, useT, type MessageKey } from "../i18n";

/** Changes a bot maker should know about, newest first. */
const UPDATES: { day: string; text: MessageKey }[] = [
  { day: "2026-12-31", text: "watch.updateRank" },
  { day: "2026-12-31", text: "watch.updateSummary" },
  { day: "2026-12-29", text: "watch.updateLive" },
  { day: "2026-12-29", text: "watch.updateSeating" },
  { day: "2026-12-22", text: "watch.updateForfeit" },
  { day: "2026-12-20", text: "watch.updatePartners" },
];

export default function Updates() {
  const t = useT();
  const locale = useLocale();
  const day = (iso: string) => new Date(iso).toLocaleDateString(locale, { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  return <>
    <h2 className="sect" id="updates">{t("watch.updates")}</h2>
    <ul className="updates">{UPDATES.map(({ day: iso, text }) => <li key={text}><time dateTime={iso}>{day(iso)}</time>{t(text)}</li>)}</ul>
  </>;
}
