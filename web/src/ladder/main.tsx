import { createRoot } from "react-dom/client";
import { locale, t } from "../i18n";
import { isNative } from "../native";
import Board from "./Board";
import Start from "./Start";
import "../tokens.css";
import "../site/chrome.css";
import "../site/site.css";
import "./ladder.css";
import "./standings.css";
import "./live.css";

const root = document.getElementById("board");
// The iOS app shows no ladder: a /ladder link opened inside it goes home.
if (isNative()) location.replace("/");
else if (root) {
  document.documentElement.lang = locale();
  const start = /^\/ladder\/start\/?$/.test(location.pathname);
  const botId = /^\/ladder\/bots\/([^/]+)\/?$/.exec(location.pathname)?.[1];
  const versus = botId && (new URLSearchParams(location.search).get("vs") ?? undefined);
  if (!botId) document.title = start ? `${t("watch.build")} · Sheng Ji` : t("watch.ladderTitle");
  // The server's page is in English and already shows the standings, so an
  // English reader keeps it until the script's own is drawn with its data.
  const drawn = locale() === "en" && !start ? document.createElement("div") : root;
  const show = drawn === root ? undefined : () => root.replaceChildren(drawn);
  createRoot(drawn).render(start ? <Start /> : <Board botId={botId} versus={versus === botId ? undefined : versus} onSettled={show} />);
}
