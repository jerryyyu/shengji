import { createRoot } from "react-dom/client";
import { locale, t } from "../i18n";
import { isNative } from "../native";
import Board from "./Board";
import "../tokens.css";
import "./board.css";

const root = document.getElementById("board");
if (root && !isNative()) {
  document.documentElement.lang = locale();
  document.title = t("watch.ladder") + " · Sheng Ji";
  const botId = /^\/ladder\/bots\/([^/]+)\/?$/.exec(location.pathname)?.[1];
  createRoot(root).render(botId ? <Board botId={botId} /> : <Board />);
}
