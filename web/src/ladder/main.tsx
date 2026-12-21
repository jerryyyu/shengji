import { createRoot } from "react-dom/client";
import { locale, t } from "../i18n";
import { isNative } from "../native";
import Board from "./Board";
import Start from "./Start";
import "../tokens.css";
import "./board.css";

const root = document.getElementById("board");
if (root && !isNative()) {
  document.documentElement.lang = locale();
  const start = /^\/ladder\/start\/?$/.test(location.pathname);
  document.title = t(start ? "watch.build" : "watch.ladder") + " · Sheng Ji";
  const botId = /^\/ladder\/bots\/([^/]+)\/?$/.exec(location.pathname)?.[1];
  if (start) root.classList.add("narrow");
  let page = <Board />;
  if (start) page = <Start />;
  else if (botId) page = <Board botId={botId} />;
  createRoot(root).render(page);
}
