import { memo, useEffect, useRef, useState } from "react";
import { useMenuKeys } from "../useMenuKeys";
import { usePresence } from "../usePresence";
import { usePopLayer } from "../popLayer";
import { OFFLINE } from "../offlineMode";
import { COPIED_MS, shareInvite } from "../codes";
import LeaveSheet from "./LeaveSheet";
import { conn } from "../ws";
import { rounds } from "../roundTelemetry";
import { SettingsMenuRows } from "./SettingsList";
import { useNearbySoakMarker, useNearbyUi } from "../nearbyGate";
import { tapHandlers } from "../tap";
import { useT } from "../i18n";

/** The table's one `⋯` menu, the same on a phone and a desktop; the header
 *  beside it holds only the game's state. Its rows, in order: the game's
 *  mode as a label (Ranked or Casual, not a switch; Unranked this round
 *  for the round a newcomer joined at a ranked table), the table's
 *  own rows as the table panel draws them (the code with its Invite link,
 *  then Allow joiners for the table's opener), the player's settings (the
 *  same list as Me's: Coach, Sound, Haptics in the app, How to play), then
 *  a red Leave game, which closes the menu and opens the one leave sheet.
 *  Offline there is no code and no invite: an offline game plays to its end
 *  on this device. A nearby table is the exception: its code is in the same
 *  place, without the Invite link (the code is the only way in), and its
 *  host has Allow joiners. Labels only, no sub-lines.
 *
 *  Keyboard: Enter or Space on `⋯` opens it with focus on the first row,
 *  ArrowUp and ArrowDown move between rows (wrapping), Home and End go to
 *  the ends, and Escape closes it and returns focus to `⋯`. */
export default memo(function HudMenu({ room, mode, ranked = false, guest = false, offline = OFFLINE, nearby = false, allowJoiners, opener = true }: {
  room: string; ranked?: boolean; offline?: boolean;
  /** A nearby table: offline, with its code and Allow joiners. */
  nearby?: boolean;
  /** The game's mode, a plain label at the top of the menu; the header carries none.
   *  "Unranked": the round a newcomer joined at a ranked table. */
  mode?: "Ranked" | "Unranked" | "Casual" | undefined;
  /** A guest seat: the leave sheet speaks of no ranking. */
  guest?: boolean;
  /** The table's "Allow joiners" switch; undefined at a table without one. */
  allowJoiners?: boolean | undefined;
  /** You opened this table: only the opener sees Allow joiners. */
  opener?: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [asking, setAsking] = useState(false);
  const [copied, setCopied] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  // the row to focus after the next render
  const focusNext = useRef<"first" | "last" | null>(null);
  const presence = usePresence(open);
  // drawn in the screen's pop-up layer, under `⋯` (popLayer.tsx)
  const layer = usePopLayer(rootRef, presence.mounted);

  // the rows a keyboard can act on, in order
  const { items, onKeyDown: onMenuKey } = useMenuKeys(
    menuRef, "[role='menuitem']:not([aria-disabled='true']), [role='menuitemcheckbox']");

  useEffect(() => {
    const want = focusNext.current;
    if (!open || want === null) return;
    focusNext.current = null;
    const list = items();
    const target = want === "last" ? list[list.length - 1] : list[0];
    target?.focus();
  });

  // outside tap / Escape closes. Escape hands
  // focus back to the `⋯` button; an outside tap leaves focus where it lands.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (rootRef.current && !rootRef.current.contains(t) && !menuRef.current?.contains(t)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      close();
      triggerRef.current?.focus();
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  });

  const close = () => setOpen(false);

  const invite = () => {
    // mid-game a bot's seat may or may not be open to a joiner (a pending
    // join, a ranked table's rules), so the menu sends the plain ask
    void shareInvite(room, "three").then((didCopy) => {
      if (!didCopy) return;
      setCopied(true);
      window.setTimeout(() => setCopied(false), COPIED_MS);
    });
  };

  const askLeave = () => {
    // the alert hands focus back to whatever had it: the `⋯` button, not a row that is going
    triggerRef.current?.focus();
    setOpen(false);
    setAsking(true);
  };

  const joiners = opener && (!offline || nearby) ? allowJoiners : undefined;
  const showCode = !offline || nearby;
  // the soak's rows and the code's hidden-switch taps (nearbyUi.tsx), at a nearby table only
  const nb = useNearbyUi();
  // the Beta's hidden switch, marked by a dot after a nearby table's code
  const soakOn = useNearbySoakMarker() && nearby;

  return (
    <div className="hud-more" ref={rootRef}>
      <button
        ref={triggerRef}
        className="hud-more-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("table.more")}
        title={t("table.moreTitle")}
        {...tapHandlers(() => {
          if (open) { close(); return; }
          focusNext.current = "first";
          setOpen(true);
        })}
        onKeyDown={(e) => {
          // ArrowDown / ArrowUp on the closed button open the menu at its first / last row
          if (open || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
          e.preventDefault();
          focusNext.current = e.key === "ArrowDown" ? "first" : "last";
          setOpen(true);
        }}
      >
        ⋯
      </button>
      {presence.mounted ? layer.portal(
        <div className={`hud-menu${presence.className ? ` ${presence.className}` : ""}`} role="menu"
             aria-label={t("table.more")} aria-hidden={!open || undefined} inert={!open || undefined}
             ref={menuRef} onKeyDown={onMenuKey} style={layer.style}>
          {mode ? <div className={`hud-menu-mode ${mode.toLowerCase()}`} role="none">{t(mode === "Ranked" ? "table.modeRanked" : mode === "Unranked" ? "table.modeUnrankedRound" : "table.modeCasual")}</div> : null}
          {showCode ? (
            <div className="hud-menu-code" role="none">
              <span className={`hud-menu-code-text${soakOn ? " soak-on" : ""}`}
                    aria-label={t(soakOn ? "table.codeAriaSoak" : "table.codeAria", { code: room.split("").join(" ") })}
                    {...(nearby && nb ? tapHandlers(nb.nearbyMenuTitleTap) : {})}>{room}</span>
              {offline ? null : (
                <button className="hud-menu-row hud-menu-invite" role="menuitem" {...tapHandlers(invite)}>
                  {copied ? t("table.linkCopied") : t("table.inviteLink")}
                </button>
              )}
            </div>
          ) : null}
          {joiners === undefined ? null : (
            <button className="hud-menu-row joiners-row" role="menuitemcheckbox" aria-checked={joiners}
                    {...tapHandlers(() => conn.send({ type: "table_allow_joiners", on: !joiners }))}>
              <span>{t("table.allowJoiners")}</span><span className={`ios-switch${joiners ? " on" : ""}`} aria-hidden="true" />
            </button>
          )}
          {nearby && nb ? <nb.NearbyMenuRows close={close} /> : null}
          {showCode ? <div className="hud-menu-sep" role="separator" /> : null}
          <SettingsMenuRows onOpenPage={close} />
          <div className="hud-menu-sep" role="separator" />
          <button className="hud-menu-row leave" role="menuitem" {...tapHandlers(askLeave)}>
            <span>{t("table.leaveGame")}</span>
          </button>
        </div>,
      ) : null}
      {asking ? (
        <LeaveSheet context={{ kind: "game", ranked, guest, practice: offline }}
                    onStay={() => setAsking(false)}
                    onLeave={() => { rounds.left(); conn.send({ type: "table_leave" }); setAsking(false); }} />
      ) : null}
    </div>
  );
});
