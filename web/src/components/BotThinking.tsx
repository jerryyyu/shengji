// What a bot's seat says while the table waits for it.
import { useEffect, useState } from "react";
import { useT, type MessageKey } from "../i18n";

const BOT_BANTER: Record<"bury" | "play", readonly MessageKey[]> = {
  bury: ["table.banterBury1", "table.banterBury2", "table.banterBury3", "table.banterBury4"],
  play: ["table.banterPlay1", "table.banterPlay2", "table.banterPlay3", "table.banterPlay4"],
};

export function BotThinking({ phase }: { phase: "bury" | "play" }) {
  const t = useT();
  const [line, setLine] = useState(() => Math.floor(Math.random() * BOT_BANTER[phase].length));
  useEffect(() => {
    const timer = window.setInterval(() => {
      // Pick another cosmetic phrase; never repeat the currently visible line.
      const offset = 1 + Math.floor(Math.random() * (BOT_BANTER[phase].length - 1));
      setLine((n) => (n + offset) % BOT_BANTER[phase].length);
    }, 3200);
    return () => window.clearInterval(timer);
  }, [phase]);
  return (
    <>
      {/* The seat's gold edge shows whose turn it is; this status is for screen readers. */}
      <div className="thinking sr-only" role="status" aria-live="polite">
        {phase === "bury" ? t("table.choosingBury") : t("table.consideringPlay")}
      </div>
      {/* Cosmetic copy only; no card identities, scores, or search reasoning.
          Keep rotation outside the live region so screen readers are not spammed. */}
      <div className="bot-banter">{t(BOT_BANTER[phase][line])}</div>
    </>
  );
}
