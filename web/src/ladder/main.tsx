import { createRoot } from "react-dom/client";
import { locale, t } from "../i18n";
import { isNative } from "../native";
import Board from "./Board";
import Start from "./Start";
import "../tokens.css";
import "../site/chrome.css";
import "../site/site.css";
import "./ladder.css";

const root = document.getElementById("board");
// The iOS app shows no ladder: a /ladder link opened inside it goes home.
if (isNative()) location.replace("/");
else if (root) {
  document.documentElement.lang = locale();
  const start = /^\/ladder\/start\/?$/.test(location.pathname);
  document.title = t(start ? "watch.build" : "watch.ladder") + " · Sheng Ji";
  const botId = /^\/ladder\/bots\/([^/]+)\/?$/.exec(location.pathname)?.[1];
  let page = <Board />;
  if (start) page = <Start />;
  else if (botId) page = <Board botId={botId} />;
  createRoot(root).render(page);
}
