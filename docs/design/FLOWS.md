# Player flows and UI decisions

This is the source of truth for how a player moves through the app: what each surface shows, which
path reaches a table, how leaving works, and the copy rule. The drawn mock of every flow is
`docs/design/mocks/core.py` (`python3 docs/design/mocks/core.py` writes `core.html` beside it);
`docs/design/mocks/build.py` draws the per-decision record (`unify.html`) and regenerates
`docs/design/COPY_CUTS.md`. Where this file and a mock disagree, this file wins.

A reversal edits the old line in place (say what it now is and when it changed); it never appends a
second, contradicting line further down. Paths below that point outside the repo are where these
files were drafted; the repo copies above are the live ones.

# Unification build spec (Jerry decisions 2026-11-14)

This spec is the source of truth for the build agents. The visuals are the mock page
`/Users/jerryyu/Projects/shengji/logs/mocks/unify/build.py`. Each section has a function there (`s1_seats`,
`one_table_ui`, `s2_bots`, `s3_leave`, `s4_connection`, `s5_tabs`, `s6_settings`, `s7_guest`, `s9_timers`), and
each one's caption, frames and decisions spell out the design and cite file:line for today's code. It is
rendered as `unify.html` (published as artifact YDdcNosqL3uYpMCwMYsHGX). Where this spec and the mock disagree,
this spec wins.

## Approved

**Section 1, one table UI for Play tables and rooms.**
- A room has no panel before its game (Jerry 2026-11-14: "We can remove it"): every created room starts at once
  with bots, a stale page's plain create included, so the green panel's pre-game `room` kind is removed and the
  panel is the waiting (queue) table's only. A room is joined only once its game is on, through a bot's seat.
- The full-screen Room lobby (`Room.tsx`) and the join-by-code seat picker (`Lobby.tsx:350-397`) are removed.
- At a waiting table, a joiner may move to an empty seat until it taps Ready; the opener, until the table starts. The seats stay drawn where they were while you move, so you land in the cell you tapped and Us follows your column (Jerry 2026-11-27: the table redrew around the new seat, so a tap seemed to land in another cell); another table draws around your seat again.
- The owner starts; a joiner's Ready is a signal (Jerry 2026-11-26: "same for any lobby joining — it can just have a start button for the owner, but for joiners it can be ready. Duo can follow that logic", then "the owner should be able to start even if people don't mark ready" (option A: Ready is a signal; Start takes everyone seated), then "I like the Ready button for joiners even though it's not necessary"; this replaces the same day's first version, where the owner's button read "Waiting for Alice" until every joiner was Ready, which itself replaced "Everyone taps Start, and the opener gets Start now after 30 s"). The opener (a Duo's leader) has no Ready, only Start with bots, always enabled, the same button and ring as alone, which fills the empty seats; its one status line counts the joiners' Ready ("1 of 2 ready"). Everyone else, a Duo opener's partner included, has a Ready toggle beside Leave: one tap puts the ✓ on its seat for everyone (the button stays "Ready", drawn quiet and pressed), a second takes it back; its one status line reads "Waiting for Jerry to start". The owner's Start takes everyone seated and connected, Ready or not; a joiner whose socket is gone leaves when the table starts (its seat a bot's); the owner's own Duo partner must be connected, since the pair moves as one ("Your partner is not in the lobby."). Nothing starts by itself but the bots' ring: not every Ready in, not four people (who started at once until 2026-11-26). Everyone seated, owner or joiner, Ready or not, has the same 2-minute idle check (Jerry 2026-11-26: "It's fine that joiners time out now"; asked "still here?" first at a table with no timer); any tap (Ready, chat, a move) resets the clock, and one promoted to owner starts its clock then. A Ready sent just before its sender became the owner is never a Start (the panel sequence, and untagged within 5 s of the change). The ranked queue has no ready check. Server: `matchmaking.py` `_table_start_now`, `_start_bots`, `_due`, `_check_panel`.
- A refused Start with bots on your own table leaves you seated and able to retry. After reconnecting,
  the refreshed table keeps Start disabled while the server holds it at capacity. Cancellation unlocks Start
  even on the same panel. The table shows your current Ready state and releases unanswered Start or Ready taps without replaying them.
- Starting level is the opener's only. When the opener leaves, their controls pass to the next person and
  the table stays open.
- A created room has no Ranked switch: ranked play is the queue's, and Continue on a saved ranked game's.
- The created room's lobby controls are retired (Jerry 2026-11-14): Add bot, Remove bot, Remove player, the
  host's seat swap, the room's Start taps and Start now, and the room's Starting level after creation. An
  out-of-date page that sends one is refused as out of date. A refused start returns the creator to Play.
- **Allow joiners defaults to ON** for created rooms (a reversal of 11-13), and on every table Play opens.
  **Wait for people defaults to OFF**, so the bots' ring runs (Jerry 2026-11-24 confirmed both defaults). Both
  are set by the server (`matchmaking.py`: `allow_joiners: bool = True`, a new table's `wait_players` false),
  and the client reads them from its frames.
- **Chat:** every table has chat from the moment you sit. A chat row in the panel opens the table's chat
  sheet, quick phrases first, and the same log carries into the game. Play tables before the game need a new
  queue chat message.
- A room link opened while you sit at another table shows the leave sheet first.
- Play tables get no code or Invite link yet.

**Section 2, Play bots folded into Play.**
- A Ranked / Casual switch above Play, remembered per device. Guests see both, and ranked guests are a fixed
  1000 and unsaved, as today (in the iOS app, since 2026-11-22, the first online Play makes the device's own
  account instead, rated and saved; see "One account in the iOS app").
- Play joins a table of the chosen mode first, else opens your own table in that mode.
- Casual Play never seats you at a ranked table.
- A casual room with Allow joiners on and a person present is an open table.
- **The line under Play** (Jerry 2026-12-23, "Home, tidier" option A: "cool the tidy home looks great"; it replaces
  the presence line's counts of open tables, seats and people waiting): one centred line in white that is itself the
  way in to watching, "3 playing ranked ›" or "3 playing casual ›" (排位 3 人在玩 / 休闲 3 人在玩, Traditional 休閒)
  behind the green dot. It follows the Ranked / Casual switch; when only the other mode has people it names that
  mode and the switch does not move; with nobody it is "Watch a replay ›". A tap opens a table of the mode it names.
  A person counts while connected in a seat of a table a tap can open: full tables too, never a bot, a friends'
  table with Allow joiners off or a table still in its first round (`spectate.py` `_counts`). With nothing to watch at
  all, or live tables from an older server that does not count their people, the line is empty. Every state has one height, so the page never moves (`queue/watchLine.ts`,
  `queue/PresenceLine.tsx`).
- **White, grey, gold** (same mock): on the Play tab text that can be tapped is solid white, text that cannot is
  grey, and gold is Play, the title and the active tab only.
- **The foot row** (same mock; `components/PlayFoot.tsx`): on the website "Sign in · How to play · Guides" for a guest
  and "How to play · Guides" signed in, over the App Store badge; in the app "How to play · Play offline". These links
  and the line under Play ("Watch a replay") are the grey of the mode not chosen, not white (Jerry 2026-12-23: "a bit bright").
- **Update the app** (Jerry 2026-12-23: "we can make a please update button in app"; `components/AppUpdate.tsx`, picture
  approved the same day). When the server names a newer app version (`APP_UPDATE`, unset until he turns it on), an older
  app's Play tab shows one row where the website has its badge: "New app version 1.0.8" (App 有新版本 1.0.8), Update, which
  opens the App Store, and × (Not now), which puts it away for 7 days. No row at a table, in the queue, on a join, offline, on the website, or on an iPhone that cannot install that version.
  For an app older than `APP_LEAST`, which no longer works, it is the confirm sheet's centred card instead: "Update the
  app to keep playing" (更新 App 才能继续玩) with Update alone. One rule (`App.tsx` `idle`) says when Play may show the row, the card, the install-source question
  or the gift: online, at no table and in no queue, with no code or link being joined, no Play or Duo asked for, no seat
  being asked back and no table being watched (`joinUnderWay.ts`). A game in progress is finished first.
- The "Play bots" row is replaced by Casual Play. Create room stays the way to get a code for friends.

**Section 3, one Leave sheet everywhere.** It has a one-line consequence per context and the same buttons.
The host role passes on, and a ranked leave keeps "at best a draw".
- **Relaxed join rule** (Jerry: "relax the 5 min rule"; values chosen by Claude, Jerry may adjust):
  - leaving a table you joined *during the round you joined* costs a **1-minute** wait (was 5);
  - leaving at a round end, or from a **casual** table, is free;
  - the "never offered that table again" bar stays;
  - no rating cost (Jerry 2026-11-27: "For joiners that come mid round, can we not punish them if they join a
    table that has bad cards?"): the round joined mid-way is unranked for the joiner, and leaving or abandoning
    it carries no leaver cap into their next rated round; from their first rated round on, the leaver rules
    apply as to anyone;
  - copy: "Stay until this round ends, or wait 1 minute to play again."
  - told at the seat (Jerry 2026-11-27, joiner mock option B: "Yes recommended is good"): the moment a seat
    becomes yours mid-round, one table toast names it, "You took Bot 2's seat · unranked this round" (a casual
    table: "You took Bot 2's seat"), the previous holder named as the table names them; the phone table, with
    no room for a long name, says "You took a seat · unranked this round" ("You took a seat"); held until you play
    your first card (at least 4 s); for that round the ⋯ menu's mode word reads "Unranked this round" in
    place of the gold "Ranked". The round end's "Unranked · joined mid-round" and the leave sheet's line are
    unchanged. The state frame's optional `took_seat` carries the name: the holder before you, from any
    mid-round claim (an open-table join, or a by-code take of a bot's or a dropped player's seat), sent only
    during that round. It is presentation only; `joined_round` alone sets the menu word and the rating and
    leave rules. The hold lives in the toast store, so How to play and back keeps it; the first card, the
    round end or leaving the table lets it go, and a newer toast supersedes it (the newest wins; the line
    is not brought back over or after it). No new surface or message.

**Section 4, connection.** One "Reconnecting…" pill, Retry after 10 s, a full-screen state after 30 s (when the bot takes a dropped seat), and a
bad code shown inline under the code box. Outside a table or queue, How to play, Support, Privacy and Terms
hide both the pill and the full screen. The outage clock keeps running so returning to Play shows the current
recovery state immediately. The 30 s is one window on both sides (Jerry 2026-11-26, option B):
`LOST_AFTER_MS` in `ConnectionPill.tsx` equals the server's `TAKEOVER_AFTER`, pinned by
`server/tests/test_client_server_constants.py`. Each side counts from when it sees the drop; at a table this device
sees a silent drop within one missed pong (`TABLE_PING_MS` + `TABLE_PONG_MS`, 14 s at most), so the full screen
comes 30 to 44 s after the network goes. One wording. The same pill, in the same place, says "A bot holds your
seat · I'm back" once the socket is open again while a bot still plays your seat (simplification 4, below).
The pill shows at a table or in a game. On the Play tab with no table the presence line is the one status:
"Connecting…" until the socket opens, then the line under Play, or "Offline" once the app's Play plays on this device
(a browser stays on "Connecting…"); the 30 s full screen still comes (Jerry 11-15).
Leave game while the socket is down, or one whose socket closes before the server's answer, goes to Play at once;
the next socket takes this page's own seat back by its token and leaves it (`ws.ts`, no new send site, up to three
sockets, also after a reload or relaunch within 90 s),
so the bot covers the seat at once instead of after a dropped seat's 30 s and a ranked Leave counts as one.

**Section 5, tabs.** The same three tabs (Play / Leaderboard / Me) on phone, iPad and desktop; a viewer the
Collection is shown to has four, Collection third (Jerry 2026-11-26, below). Stats and
Games become a switch inside Me. The Leaderboard is the phone's column at every width, centred and capped like
Me; your own row keeps "(you)" in view when a long name truncates (Jerry 11-15). Every row, your own
included, ends its name with the day streak, a gold "🔥N" and no word (the same in Chinese), when N is 2 or
more: consecutive US Eastern days with at least one finished online round, today or yesterday the latest,
computed on the server (Jerry 12-02). Offline and Nearby rounds do not count. Me's header shows the
viewer's own streak the same way after the name, the same server number (`day_streak` on the stats call), and
nothing under 2; no tile, label or line is added.
The wide layout (700px and up) has no top bar strip: the tabs float as the glass pill group centred at the top
and the account chip at the top right, over the page background, and no tab shows a corner wordmark (Play's page
carries the 升级 SHENG JI title). Jerry 2026-11-26: "can we just remove the top bar entirely? and we can keep the pills".
The Leaderboard is one board: every ranked player by rating, with no period switch (Jerry 2026-12-17: "lets do a
one board for leaderboard"; it replaces This week / All time). A row whose player had a ranked round in the last
seven days ends its name with a small dot in the presence line's green, after the streak, with no word; nothing
else on a row changes and no row is dimmed. Each row ends in its rating, with no places moved (Jerry
2026-11-27: "The up down is not that meaningful"), and the top three's ranks sit on gold, silver and bronze
discs (Jerry 2026-11-24).
A page is one layer on the page background at every width: no raised card behind How to play (which keeps its
two columns from 900px, a sideways phone excepted), Support, Privacy or Terms of use. Real surfaces keep theirs: the table panel, sheets and dialogs,
grouped list rows, Me's stat tiles and How to play's diagrams (Jerry 11-15).
The phone lobby is portrait (Jerry 2026-11-15: "Yes let's lock lobby to portrait"): the app locks every lobby
screen (Play and its panels and sheets, Leaderboard, Me, How to play, saved games, Support, Privacy, Terms of use) to portrait
in a phone-sized window (shorter side under 600pt: an iPhone, a foldable iPhone folded) and the table to both landscapes;
a larger window (an iPad, a foldable unfolded) turns freely, and a fold or unfold mid-game applies or releases the lock; the web cannot lock, so a phone held sideways (under 501px tall)
shows the same portrait column, centred under a capped tab bar, and scrolls; the Play tab's preview gives way
there, so Play and Duo sit clear of the tab bar in the first view. The lobby has no sideways design
of its own; the table keeps its landscape layout.

**Section 6, settings.** One settings list (Coach, Sound, Haptics on native only, How to play) in both Me and
the ⋯ menu. "Kitty 8 cards" moves out of ⋯. Me alone adds a Language row before How to play: its value is
the choice, and a tap opens the choices in place under it, as Edit name opens its field (Follow system,
English, 简体中文, 繁體中文, in the app and on the website alike). Follow system is the default: a device or browser
whose first language is Chinese reads it in its script (Hant, TW, HK and MO read 繁體中文 in Taiwan usage, every
other Chinese tag 简体中文), every other reads English. No sheet, no new surface. For a viewer the Collection is
shown to, Me also adds **Show companions at the table** (牌桌上显示伙伴 / 牌桌上顯示夥伴) after the switches, before
Language (Jerry 2026-11-27: "i dont really like the show at table toggle in collection- should it be under settings?"
then "yea"); the ⋯ menu has neither row.

**Section 7, guest name.** One name control: the chip opens the same edit sheet on every tab. Me shows the
guest's name and initial with "Guest · not ranked" (cut to "Guest" by the copy rule; the iOS app's own account
reads "On this iPhone only" there, "On this iPad only" on an iPad, since 2026-11-22).

**Section 9, timers.** One ring component with one rule, including a thin ring on other players' turns.
**The ring shows the seconds left as a number** (Jerry). Your own ring runs the whole move time. The Your table
pill shows the bots' countdown, not elapsed time (the queue strip until 2026-11-14, simplification 6).

## Not decided (do not build)
- Section 8, game over / Next game.

## Offline (Jerry 2026-11-14: "we should just keep offline, dont go online")
- **App only** (Jerry 2026-11-16: "Let's remove it from web"). Every offline entry below shows only in the iOS app, detected by `isNative()` in `native.ts` through `offlineOffered()` in `components/offlineGame.ts`. A browser has no service worker, so its offline play worked only on a page already open, and against SmartBot rather than the app's release bot. In a browser the Play tab's foot row reads "How to play · Guides", after a guest's "Sign in" (Guides since 2026-12-21, Jerry approving Fable's site nav: it opens the guides hub in the reader's language and hides while a table, a queue or a code join is the page; a Bot ladder link joins it once the ladder is announced, behind `LADDER_ON_HOME` in `web/src/site/links.ts`), the full screen offers Retry alone, Play with no connection keeps its own controls disabled under "Connecting…", and the on-device server chunk is never fetched. `?offline=1` still opens a page offline (tests and development).
- With no connection, Play opens your table with 3 bots on the device: the same panel, "Offline · not rated", Casual only (Ranked disabled with "Ranked needs a connection"). Duo, rooms and chat are disabled with a one-line reason. The offline table is the panel's `offline` kind (`offlineModel` in `queue/tableModel.ts`, drawn by `TablePanel.tsx`), and the offline Play block draws the online Play controls (`ModeSwitch`, `PlayRow` in `queue/Ranked.tsx`, `PresenceLine` in `queue/PresenceLine.tsx`, `CodeRow` in `Lobby.tsx`) disabled.
- The line under Play becomes a grey "Offline · you'll play the bots on this device".
- **An offline game stays offline.** A sign-in finishing after Play offline keeps the local or Nearby seat. The next online connection uses the restored account. A Play, Duo or Join still waiting for sign-in expires when switching to offline or Nearby. When the connection returns there is no automatic switch and no mid-game prompt. The game continues on the device. `offlineGame.goOnline()` runs only once the offline table is left (`components/OfflinePlay.tsx`). After you leave the offline table, Play is online again as normal, in place (simplification 7).
- The section 4 full-screen connection state offers "Play offline with the bots" next to Retry, replacing today's silent switch inside "Play bots" (`Lobby.tsx:244-247`).
- Offline games in local stats: not decided.
- Offline games do NOT count in Me's stats (Jerry 2026-11-14).
- The iOS app with no network at launch opens the Play tab's offline state, not a separate start screen (Jerry 2026-11-14: yes).
- Timer rings: the seconds number must not touch or overlap the ring stroke (Jerry 2026-11-14).

## Play nearby (Jerry 2026-11-19: "the existing Play offline → the offline table panel … gets a Nearby switch"; 2026-11-20: "Let's build UI")
Behind the nearby flag (`offline/server/nearby/flag.ts`), decided at run time by the app binary alone (`nearbyGate.ts`): on only where the ShengjiNearby plugin is registered and its `capabilities()` say reviewed (the App Store build), Beta or the device test's Debug build. A browser sees none of it: the live site carries the code, but the nearby UI (`nearbyUi.tsx`) is imported only after that answer. The App Store build has Play nearby and none of the test tools below: its plugin reports no `logFile`, `chaos` or `debug`, its bundled page is built without them (`VITE_SHENGJI_APP_STORE=1`, `testTools.ts`), and `web/ios/flavor_guard.sh` refuses an App Store archive that has them. The device test's soak rows (Autoplay, Chaos, Clear log file, Upload log now, Copy soak summary) need the plugin's `logFile` as well. In the Beta all soak and log rows (Copy log, Clear log file, Upload log now, Autoplay, Chaos, Copy soak summary) are behind the hidden switch (five taps on the ⋯ menu's table code); while it is on, a dot after the code marks it (no text; its accessible name adds ", soak tools on"). The log file and its upload run wherever the plugin reports `logFile`, switch on or off; the first upload goes a minute after the page's start. While a soak runs, its controls (Autoplay, Chaos, Stop soak) are reachable from every page, not only the table's ⋯ menu: in the device test inside the existing Log pane, in the Beta behind a pill in the Log tab's corner (labelled Autoplay or Chaos, whichever runs) that shows only while the soak runs. Stop soak turns both off and drops the kept soak, so a relaunch does not resume it. The pill and its pane are the Log pane's own layer (`nearbyDebug.tsx`), not a new surface. App only.
- **Entry: Play offline, unchanged.** The offline table panel (`offlineModel`) gains one row, a **Nearby** switch in the setting-row style (`.q-wait.tp-switch`), label only. Surfaces added 0, removed 0. The tag stays OFFLINE.
- **Host.** Off is today's solo table. On: the first time, the iOS Local Network alert (the audit's `NSLocalNetworkUsageDescription`); then the panel is the nearby lobby (`nearbyRoomModel`): the three bot seats become open seats, a code row with the 5-character code and no Invite link, the Bots row (the host picks Beginner, Standard or Advanced with the same select, from the level the solo table had; joiners read it; the bots that fill the open seats at Start, or cover a dropped seat, play at it), no Chat row (nearby tables have no chat). Off again (before anyone has joined) is the solo table; once someone has joined the switch is locked and Leave ends the table for everyone. Leaving a hosted game returns the host to Play without reopening the solo panel. Don't Allow: the switch falls back off and the panel's one status line reads "Nearby tables need Local Network access. Open Settings" (the link opens the app's page in Settings).
- **The host starts; a guest's Ready is a signal, as at an online table (Jerry 2026-11-26, Section 1; this replaces "Start = wait for ready", where each person's Start was their ready and the table began once all were in).** The host has Start with bots (`table_start_now`), always enabled, and "n of m ready" over its guests once someone has joined; a guest has Ready (its ✓; a second tap takes it back) beside Leave, under "Waiting for Mei to start". The host's Start takes everyone seated, Ready or not; a guest whose link is down does not hold it (a bot covers its seat after its window and the guest can come back by token), and a seat whose hold ran out is free again. Nothing starts because every guest is Ready. From the moment a second person sits, the bots' ring runs 60 s (matchmaking.py `BOT_FILL_SECS`); when it runs out, bots take the open seats. The host alone has no ring: the table waits for people, as the online Wait for people does. There is no host migration (it would copy every hand to another phone), so a guest never becomes the host and its Ready can never become a Start.
- **Joiner.** The normal code box (online Play, or the offline Play state, where the box is live with nearby play) takes 5 characters only when nearby play is offered; Join enables at 4 (online) or 5 (nearby), and the nearby line under the box appears at the 5th character. Join → the alert (first time) → the existing join-code panel, tag OFFLINE, title "Join K7Q2M", one status line "Looking for the table…" → the seat picker (every open seat a pick, the host's partner seat first) → Join → the nearby lobby, ready as above. Not found (after one automatic retry): "No table nearby with that code" and the primary reads "Try again". Denied: back at the code box, code kept, with the denied line; coming back from Settings retries on its own. "Turn on Wi-Fi to play nearby" shows only on a real Wi-Fi failure; nothing checks Wi-Fi first.
- **Joining a game in progress, as the online by-code join.** With Allow joiners on, a look after the start lists the people and the seat picker offers every seat a bot plays (a dropped person's seat once its 60 s hold has run out, and a seat left by choice at once: the hold is for drops); Join takes it over at once, mid-round, with the seat's hand, and the bot stops playing it ("Mei took Bot 2's seat"). Its token resumes it like any nearby seat. Only the seat's token takes a held seat back; a join without it is a newcomer from whatever address it comes, so a phone that lost its token (after a Leave, or past its two hours) gets a bot's seat, or its own once that seat may be taken over, and nothing with Allow joiners off. No such seat, or Allow joiners off: "That table is full". A connected person's seat is never offered.
- **The ⋯ menu at a nearby table** shows the 5-character code in the online code row, without the Invite link, to the host and every joiner, so a phone that dropped out can come back by it; the host also has Allow joiners there.
- **The link dot.** At a nearby table only, a dot in the header's left group: green while linked (a joiner: its link is up and the host has answered its resume; the host: every person's seat connected), amber and pulsing while a link is made again (no pulse under reduced motion), grey once the host is gone. No text; its accessible name is the pill's words. A joiner's new link counts as connected (pill gone, moves enabled) only once the host has bound the seat and sent its state; when the phone's network comes back, a fresh attempt starts at once. A move's answer that takes a moment over the radio is not a stall: Play says Sending… only once the answer is 1.5 s late. With a Wi-Fi network joined the link uses only that network (peer-to-peer Wi-Fi stalls while the radio also serves it); with none joined (the subway, airplane mode with Wi-Fi on) it runs peer-to-peer. A peer-to-peer link keeps the joiner's browse running and, during a game, a tiny keepalive both ways every 250 ms, so it does not go silent between moves. Repeated taps of Next round send it once.
- **The one copy-rule exception**, listed in `queue/copyRule.test.tsx` (`UNDER_CONTROL_EXCEPTION`): under the code box, for a nearby code only, either "This is a nearby table. Sheng Ji will ask to use your local network to find it." (until iOS has asked once) or the denied line with its Open Settings link. Nothing else sits under a control.
- **The move clock, as a timed online room.** With two or more people at the table, a present player has 60 s for each bury, play and round-end Next; then the bot makes that one decision, and after two in a row (or three in a round) the seat is away until the player taps back (the existing ring, Away tag and held pill). A player whose link drops mid-decision finds the clock where it stood at the drop when they are back (time away counts for nothing, so no strike comes of it), with at least 15 s left. A pause of a phone's own page (its JS frozen, or in the background) is not counted against anyone: the host's pause stops every move clock, the declare window and a dropped seat's wait for its bot, and ends no link; a joiner's keeps its link, and the joiner's 65 s "host left" window counts only its own awake time. Alone with bots there is no clock.
- **Lobby seats.** A seat whose phone dropped in the lobby is held 30 s for its owner (longer than a stuck link takes to come back), then opened again; a phone back with its token resumes that seat; one back without it takes a free seat, and its old one opens after the 30 s. While a seat is held the table does not start without its person: a Start they tapped before the drop still counts, and otherwise the others wait for them or for the hold to end. A new seat (lobby or mid-game) whose phone never shows the host it has the seat's answer (its socket's next ping after the answer) within 20 s, the answer lost on the way, is given up as by a Leave once its link is gone, unless the phone took it back by its token: no seat is held for a phone that never had it. Leave closes the link only after the host has it: a Leave tapped while the link is down, or one whose link goes before the host's answer, goes out on the next link as it opens (for up to 30 s), so the seat gets the bot at once instead of a dropped seat's 60 s; the page stays in the lobby and never sees that link's frames.
- **Game end: none, as at an online table** (the final decision of 2026-11-14, "keep games endless"; server.py's tables and the nearby room both play with no games-to-win). A team holding A that wins its round wins a game: the round end says so, the HUD's games score counts it and the levels start over, and Next goes on. The table ends only by the host's Leave or the host's window, so the joiner's token is forgotten then, not at a game over.
- **Drops and the host away.** A joiner who drops rejoins by its resume token with backoff; meanwhile its seat shows Reconnecting and the bot covers it after 60 s (the existing flow). A joiner that stops answering the link's ping for 20 s counts as dropped. The host's app keeps its table while iOS allows in the background and advertises it again with the same code on return; joiners rejoin by token. After 60 s away the table ends for everyone, and a joiner sees "The host left. The game is over." on the existing full-screen connection state, with Leave in place of Retry.
- **A joiner's app restarted.** The seat token is kept on the phone by the table's code (`nearbyJoin.ts`, one per code, the newest four, two hours from its last write) and goes with the code box's Join of that code, so an app iOS ended in the background, or one reopened, types the code and takes its own seat and hand back when Join is tapped on the picker's first glow. That glow is the held seat: the peek carries the kept token, and the host answers that phone alone with the seat the token resumes (`held_seat`, or none when it does not know the token), never the token or anyone else's seat; the picker starts there, and an untapped Join resumes it. With no held seat it starts on the host's partner seat, else the first free one. An older host gives no `held_seat`: the picker starts on the seat kept with the token only while the peek shows it open (a listed seat is someone's, and a name cannot tell whose), else on the default open seat, and every Join with a token names the glowing seat as the choice, so the host resumes the token's seat when it glows and moves the phone to the glowing seat otherwise. Either way, what glows is where Join puts you. A seat the player taps is a choice: when it is free the held seat moves there (before the start) or is given up to its bot and the tapped seat taken over (in a game), so the phone plays one seat; a tapped seat no longer free resumes the held one. The picker draws the seats around its first glow while a tap moves you, so the tapped seat glows where it was tapped. It is forgotten on Leave, on the host's end of the table, after the host's window, and at game over; a token the table does not know joins as a newcomer, and the new seat's token replaces it. When every seat is taken (its own is held for it), the table answers full and the join sends the kept token once on a new link with no seat picked; the host seats it by the token, and a refusal is the full outcome and forgets the token. A seated phone's resume with a token the table no longer knows (its seat was taken over, or freed) is refused, never seated elsewhere: the phone forgets the token and shows the table's seats again, so the player picks one. A code is drawn at random for each table (about 1 in 33 million to repeat), so a kept token reaches another table only by that chance, and is a newcomer's there. Never in the log, never sent to the game server.
- **Reused, unchanged:** Play offline, the offline panel frame, the join-code panel and its seat picker, Reconnecting…, A bot holds your seat, the full-screen state. `flows.test.ts`: no new surface; the joiner's peek and join are sent from `nearbyJoin.ts`, the code box's nearby half, listed in JOIN_SITES beside `codeJoin.ts`; the leaves from `OfflinePlay.tsx` and `ws.ts` (LEAVE_SITES).
- **Accepted risk: a 5-character code** (Jerry 2026-11-20: "stakes are low for a friendly game, you don't get rating from this"). The code keys the link (PBKDF2-HMAC-SHA256, 150,000 iterations, per-table salt). 5 characters from the 32-character alphabet are 25 bits, under the audit's 30-bit floor. Estimate: an outsider who records a game's radio traffic could try every code offline in roughly 10 GPU-minutes (one high-end GPU; half that on average) and then read that recorded game's hands. Accepted because nearby play is unrated, casual and in person. Live play by the players is not affected; the risk is to a recording read afterwards.
- **Never online.** Nearby frames go phone to phone only; telemetry is off during a nearby session (`NEARBY_SESSION`), which only adds to the offline digest's counts, and the page does not switch online while one is live.

## Copy rule (Jerry 2026-11-14: "i dont think we need the metadata in play page … take a pass to minimize the metadata / subtexts")
- Switches and rows take a label only, with no sub-line: "Ranked", "Allow joiners", not "Rates signed-in players" or "On by default: …".
- No explanatory notes under controls on the Play page. At most one short status line per panel, and only when it changes what the player does next (a timer, "1 of 2 ready", the leave cost).
- Drop kickers, hints and repeated context where the layout already says it (e.g. "Tap a green seat to move" once at most, "Others can join as they arrive" not at all).
- Explanations belong in How to play and the coach, not under controls.
- **The panel title (Jerry 2026-11-26, decision mocks section 2).** Every panel you sit at is titled "Your table" (我的牌桌), a Duo, formed or still holding the partner seat, "Your Duo" (我的组队); this replaces "You and Alice" / "You, Alice and Li", which named the seated people the seats already name. The Join panel keeps "Join Alice", where the name is the news; the offline table keeps "You and 3 bots". The live region's sentence still names the people (`tableText.ts` `announcement`).
- Jerry's examples of too much subtext (cut entirely): "Tap a green seat to move", "Jerry opened this table", "Invite by link or code", "Bots sit in empty seats". A panel is its title + seats + at most one live status (a timer / "1 of 2 ready") + buttons.

## Every table has a code (Jerry 2026-11-14: "for Play → your own table on ranked, i think we can also show the room code and the create room settings similar to what we do for casual rooms")
- When Play opens your own table (ranked or casual), it gets a code with Invite link and the same table settings a created room has (the Allow joiners switch; Starting level for the opener). This reverses section 1's "no code for Play tables yet". Since 2026-11-22 (Jerry, the "Your table" declutter, option B: "table settings sounds good - B lets do it") the code and its Invite are one control in the panel: the code on the left, a share mark and "Invite" on the right, one tap shares the link (or copies it, then reads "Link copied"); the ⋯ menu keeps "Invite link". A nearby table's code stays the code alone.
- The invite's message says what the table needs, in the app's language, the link after it (Jerry 2026-11-25, "三缺一" option B): "We need a 4th for Tractor. Code FW4X" / "三缺一，来打升级！房间码 FW4X" with one open seat, then two open, three open ("Play Tractor with me?", also the plain ask), and "Be my partner" only from the Duo opener whose partner seat is held. Every seat shares the table's one code, whose join takes a held partner seat first, so the message counts what that join takes: a stranger at a Duo table sends the plain ask; the ⋯ menu mid-game sends the plain ask, since a bot's seat may not be open. The same Invite control and share sheet send it. The link's preview is the table's own while a join by that code can enter it: title "Table FW4X · 1 open seat" (牌桌 FW4X · 三缺一 for a Chinese asker), the message as its description, and a 1200 × 630 card of the felt, the code and four seats with initials only (a bot as the bot mark, a departed player's claimable seat as empty), the opener's team in blue, a seat the code's join takes a dashed +. A person the Collection is on for shows their companion's round portrait in the seat instead of initials (2026-11-27: "The invite didn't show the companion"; pre-rendered PNGs, one per look, in `server/shengji/api/portraits/`); a guest, a bot and a look with no portrait keep the initial. A full, closing or ended table, an unknown code and an image URL made for an earlier state keep the site's own preview.
- **"Your table" declutter (Jerry 2026-11-22, option B), on every panel kind built on `TablePanel.tsx`.** Two or more settings fold into one "Table settings" row (`TableRows`, in place in the panel: no new surface, closed until tapped, its chevron turning down while open). The row shows its current values at its end, dimmed, as a select shows its value ("Level 2 · Standard"; on the same line, not a sub-line under it). Open, it holds Starting level, Bots, Allow joiners, then Wait for people (selects, then the switches): the opener's controls, or the values read-only for everyone else. Since 2026-11-24 (Jerry, App Screens Review item 10: "OK as proposed") every switch folds the same way on Ranked and Casual: Wait for people joins the fold (it was its own row beside the ring), so a ranked opener's Allow joiners and Wait for people are one Table settings row with no values at its end. A panel with one setting shows that row itself (Bots offline and at a nearby table). The Chat row ends in the list chevron, so it reads as a row that opens, not a text field; Start and Leave are unchanged. The queue's panels (Join, own, shared) carry no mode tag, because the Ranked / Casual switch above them says it; the offline panels and a code's Join panel keep theirs. The VS between the team columns is gone (the gap divides them), and an open seat is its dashed box with one "+" (its label still reads "Open seat, your team"); a dropped player's seat in a Join panel keeps "Alice (away)".
- A table is a table: "Create room" is no longer a separate path, because Play gives you a table with a code. Keep "Create room" only if Jerry wants it.
- Ranked tables: Starting level is fixed at 2 for rating fairness (Claude's assumption; confirm with Jerry).
- Server: a lone queue entry's own table must become a real table with a code. Today a lone entry has no server table (matchmaking.py, table created at 2 entries), so this is a follow-up to the room-table-server PR.

## Final decisions (Jerry 2026-11-14)
- **Game over:** keep games endless. When a team wins a game, the round end says so ("You & Alice win the game"), with Next game / Leave; the HUD shows the games score (e.g. "Games 1–0") after the first game won; delete the unreachable game-over card (`RoundEndModal.tsx:131-150`).
  Since 2026-11-24 (Jerry, App Screens Review item 14) a game your team wins is felt apart from a won round: the
  success tap, then a medium impact (`haptic("game")`, off with the Haptics setting), and the round end's crown
  arrives once with a short flash when the result comes in live (a table opened onto a finished game, as on a
  reconnect, draws it still, and so does Reduce Motion). No new text.
- **Join panel:** drop the leave-cost line entirely. The cost appears only in the Leave sheet.
- **Create room:** dropped entirely. Every table Play opens has a code with Invite link and Allow joiners; the Create room row and flow are removed.
- **Ranked tables:** start at level 2, fixed, with no starting-level row. Casual tables keep the opener's Starting level.
- **Bots: Standard / Advanced (Jerry 2026-11-20: "Maybe a dropdown for bot level - standard, advanced"; "im good with standard / advanced"):** a casual table has a "Bots" row after Starting level in the table's settings rows, inside Table settings since 2026-11-22 (`TablePanel.tsx` `TableRows`; no new surface; it followed Allow joiners until then), the same select as Starting level: the opener picks Beginner, Standard or Advanced (in that order; Beginner added 2026-11-24, Jerry: one more option in the same select, no new surface), everyone else reads the value. Label and the three option names only ("Beginner" / 入门, "Standard" / 标准, "Advanced" / 高级). Standard is the relaxed level: the served declare and bury, card play by the S136 search-free scorer with near-best noise (Jerry 2026-11-20: "Ok move scorer and noise then"). Beginner is the same with wider near-best noise (`relaxed_play.build_beginner`, the same package). Advanced is the served bot. At an online casual table the level is the opponents': a person's partner bot always plays Advanced (Jerry 2027-01-01: "For casual give the best bot partner possible"). It follows the seats as they are: a person who takes a bot's seat opposite gets an Advanced partner from that bot's next card, so with people on both teams every bot plays Advanced; a dropped connection changes nothing, and a person who leaves for good returns that team to the table's level. A new casual table starts at Standard (one constant, `CASUAL_BOT_LEVEL`). It is set before the game and fixed once the game starts (a room refuses it, as Starting level). A ranked table has no row and the server refuses a change; its level follows the people's ratings, unseen (Jerry 2026-11-23; Beginner 2026-11-24): the two bots opposing the people play Beginner when every person at the table rates 800 or less (a new account starts at 800 and a guest counts 800, Jerry 2026-11-24), Standard when every person rates 1000 or less and not all 800 or less, Advanced otherwise, and a person's partner bot is always Advanced, so people on both teams meet Advanced everywhere. Beginner is Standard with wider near-best noise in its card play (`relaxed_play.build_beginner`, the same S136 scorer package); it is a ranked-only level, never a casual table's Bots value. It is chosen when the game starts and again at each new game at the table (after a point is scored), from the ratings after the last round's rating write. Inside a game it only rises: each later round re-reads the people's ratings before its first card and plays the higher level once one has crossed its line (Jerry 2026-11-25: "let's recheck at boundary and fix bot to adapt strength"), never mid-round, and a rating that falls back does not lower it before the next game; a newcomer who takes a Standard seat makes that team Advanced, and a new person or a different account on the people's team (a handover, a claim, a resume as another account) rated above the table's line (800 at Beginner, 1000 at Standard) makes the table Advanced for the rest of the game; a reconnect by the same account keeps it. No frame, label or setting shows it; each bot seat is rated at its level's anchor (`ratings.BOT_ANCHORS`, Jerry 2026-11-24): Beginner and Standard 1000, Advanced 1059 (Standard plus the measured 0.47 levels/round gap at 125.5 Elo per level/round), or 1100 while `SHENGJI_ADVANCED_BOT` names its own bot, and a partner bot beside Beginner or Standard opponents 1000 (Jerry 2027-01-01); a guest seat counts 800. The offline table has the same row (Jerry 2026-11-21: Standard by default offline and at Nearby tables, the host can switch): you pick until Start, it is the only settings row there (`offlineModel`), the next offline table opens at the level picked last, and the app's offline bot plays it (`web/ios/pybot/offline_bot.py`, the server's three room bots; Beginner there from build 11). Casual default Standard, both levels offered (Jerry 2026-11-20: "standard default in casual and standard can be in offers"): Play seats strangers at, and offers open tables of, either level exactly as Allow joiners says; a stranger seated at a waiting table plays at that table's level, the opener's, as for Starting level. This replaces the "Relaxed bots" switch (off by default) of the same day.

## Duo is a table (Jerry 2026-11-14: "it's awk to be in a duo room and play room at the same time"; "A duo should be paired"; panel, not popup)
- Duo opens your own table (the same inline panel as Play), with the partner seat held for your friend. There is no separate Duo code or Duo bar: the table's code and Invite link are the Duo invite, and a code joiner takes the held partner seat first.
- A Duo stays paired. After Start, or when Play matches you, the pair moves and is matched as one, as Duo is today, and a ranked Duo is rated as a pair. One Leave, on the panel, ends the Duo for you; your partner keeps the table.
- The table is an inline panel, not a popup. Popups are only for decisions (Leave, take a seat, a Duo invite).
- Built (client): the Duo sheet, the Duo chip and the separate party code are removed (`?party=` links read as `?code=`). Between games a formed pair shows one row, "Duo with <partner>" and Leave (`party_leave`), to both members; the leader keeps Play and Duo under it.
- While device sign-in runs, the code panel marks Join busy. Not now cancels the tap. Reopening the code requires a fresh Join, which can use the same sign-in. A timeout lets you retry. Rejoin Duo stays available until the reclaim is sent or the server withdraws the seat.
- Rejoin Duo (Jerry 2026-11-27: "When I left Duo accidentally, I had no control to rejoin"; then "It should just be 'rejoin duo' and 'leave duo' options in play. Not play / duo"; mock https://claude.ai/artifact/1CJkkWK9LuHrGSf2EAq27w): while you are in a Duo between games, Play's place holds one plain line, "Duo with Sk" (和 Sk 组队), then two buttons in place of Play and Duo. While the server keeps a Duo seat for you they are "Rejoin Duo" (gold; 回到搭档桌 / 回到搭檔桌), which takes that seat back in one tap, and "Leave Duo" (离开搭档 / 離開搭檔). With nothing kept, the leader's gold button is Play, which queues the pair as before, and the other member has Leave Duo alone. Leave Duo goes through the one Leave sheet and sends `party_leave`, which ends the pairing. The separate "Duo with Sk · Leave" row is removed. The Ranked / Casual switch, the presence line and the code box stay. Three kinds of seat are kept: your Duo table, left while still alone at it (Leave or a drop), held with its code, settings and chat for 5 minutes, the window an empty casual room keeps a seat (its code finds no table for anyone else meanwhile; Rejoin Duo and Leave Duo show with no line, and that Leave Duo's `table_leave` gives the table up); a partner's seat that the opener's table holds again; or, while the Duo stands, your seat in the Duo's casual room, left by choice (the seat-back rule; a ranked room keeps its bar). Rejoin Duo is its own reclaim (`table_join` with `rejoin`), never a plain join: it takes back that one seat in that one place, the room being the one this Duo last started together, and when the seat has gone (taken by someone else, even while the tap was on its way) it joins nothing and the Play tab quietly shows the Duo's Play again; a kept partner seat that someone else takes is withdrawn at once. Server: `matchmaking.py` `_keep`, `_back`, `_rejoin`, `_revalidate_kept`, `Party.room`, `server.room_back`. Client: `queue.rejoinDuo` (`queue/store.ts`), `DuoBlock` in `queue/Ranked.tsx`.
- The Duo's leader owns its table (2026-11-26, the owner-starts rule in Section 1, Ready a signal; this replaces the same day's "the leader's main button is Waiting for Alice until her Ready", which replaced "both tap Start, then the leader's Start with bots while the pair searches" of 2026-11-25): the partner has Ready (its ✓; a second tap takes it back) beside Leave under "Waiting for Jerry to start", and the leader's main button is Start with bots, always enabled, the same button and ring as a single at its own table, in ranked and casual (a ranked Duo gets its rating-matched bots). The pair is matched with strangers whether or not the partner is Ready, as before; there is no "Finding a table" state and no "N of 2 ready" line. Only the leader starts with bots; a partner who is reconnecting holds the leader's Start ("Your partner is not in the lobby."). Leave stays the way out.

## Decisions 2026-11-14 morning (Jerry)
1. Duo flow as mocked (core.html section 5, "Duo: one table, paired"): approved, build it.
2. Allow joiners is the opener's switch only (server and client); others see nothing (copy rule).
3. Offline copy: plain "Offline" (cut the subtext); "Offline · you'll play the bots on this device" and "Ranked needs a connection" are dropped.
4. Round end: the top stays minimal (the title, the ladder, one status line, buttons in a row), and Details holds the kitty (cards, points, multiplier) and the last trick played. Keep that detail. Since 2026-11-26 (Jerry, round-end mock D7) the row holds Next round (widest, gold), Details (compact, the raised neutral) and Leave game (red label); since 2026-12-08 (Jerry: "Can next round be on the right side", "And leave on left") it reads Leave game · Details · Next round, the main action on the right as in the confirm sheet (a watcher's card: Leave · Details · Take a seat or Play); the centred "Details ⌄" toggle is gone. Details swaps the kitty and the last trick in for the two lanes, in the same cell, and the button reads Levels to swap back. Each view is as tall as its own content (Jerry 2026-11-26: "The end-of-round card doesn't need to be the same size for both views"), so the card grows or shrinks as it toggles, its height gliding over 180 ms (`--dur-resize`), at once under Reduce Motion; the view sits a little further under the title than the card's own gap (14 px on a phone; Jerry 2026-11-26 "just a bit more spacing between the levels and the title"), the same for both views, and the view, the points bar and the status line follow one another at the card's own gap, the Details content sits straight on the card like the lanes, with no box of its own, the Details/Levels button keeps one width, the whole card stays on screen sideways (844 × 390) with Details open at any card count, and the card no longer widens. The buttons sit the bar's 14 px rhythm below the status line. In Details the two labels share one line; the kitty and each seat's play are overlapped fans on one row, the seat's name under its fan and the winner's outlined; the card width and overlap step are solved at run time from the panel's measured width and the counts (cards a seat, kitty size), so 1 to 12 cards a seat never wrap or overflow: the step shrinks first, to the smallest that still shows each rank, then the card, then the step again at the smallest card. The bonus, when the attackers took the last trick, is one line across the panel showing its sum, "We won the last trick: 5 × 2 × 2 cards = +20" (the buried points × 2 × the cards counted, as the server scored it); where the sentence would not fit on one line it is the sum alone. The phone card is 440 wide to hold the three buttons and the row. A guest at a ranked table reads "Sign in to be ranked ›" under the result line, the same words as a link that opens the one identity sheet, drawn inside the round-end dialog (Jerry 11-20 plain text; a link since 11-22, so guests at a table reach sign-in; the "Guest" box stays gone; an account, one signed in on this round end too, sees no line); a seat taken mid-round reads "Unranked · joined mid-round" in the same place, because each explains the missing number (Jerry 11-15).
   Since 2026-11-24 (Jerry, App Screens Review item 3, design B: "B looks good for round end, replace text. We don't need level restart at 2") the result sentence ("They took 35 of 80. We go up 1, to 3.") is gone: a rank lane per team, 2 to A, labelled Us / Them in its team's colour, shows the old level outlined and the new one filled, and the attackers' points sit on a bar in their colour with the 80 mark. The status line is "Next banker: …" with a rated round's change. A won game's winners end past A on the crown and the button says Next game; "Levels restart at 2" is not said, and "Games: Us 1 · Them 0" counts the game. The new level fills in once (opacity and scale, `--dur-fast`) only when the result arrives live, and not under Reduce Motion. The result carries only the new levels, so the lanes read the old ones from the table's last state before the result; a table opened onto the result shows what the result implies (the bankers' trump rank, an unchanged level) and fills only the new level where the old one cannot be known. It fits an iPhone SE held sideways (667 × 375) without scrolling; in a landscape browser with its bars showing (about 326 tall) the ladder tightens and a won game keeps only the crown at the lane's end. In forced colours (high contrast) the ladder draws its own system colours: inactive ranks bare, the old rank in a thick dashed CanvasText frame, the new rank in Highlight; the track framed in CanvasText, its fill in Highlight, the 80 mark in CanvasText.
   The mark (Jerry 2026-12-22, approved as drawn): "升级 playshengji.com", small and grey, sits on the dimmed table under the round's and the won game's card, so a screenshot of a result says where it is from. It is there all the time, on the web and in the app and on a watcher's card, the same in every language; it is not a link or a button and screen readers skip it. It takes only the room left under the card inside the safe areas, so the card stays centred and nothing moves; where too little room is left (a landscape browser with its bars showing) it is not drawn. A won game's card on a phone has 6 px gaps instead of 8 to leave that room.
   The App Store rating ask (Jerry 2026-11-25, growth mocks section 1, option B): in the iOS app only, about 1.5 s after the round-end card of a round your team won appears, Apple's own rating sheet (StoreKit `requestReview`, through the shell's ShengjiReview plugin) is asked for at the 2nd ranked win or the 3rd casual win (online casual, offline and nearby rounds are casual; Jerry 2026-12-02, was the 5th), whichever comes first; never in the app's first session (a session starts after 30 minutes away), never after a loss, never after a round that went wrong between its deal and its result (a socket lost or an action left unanswered in that round; trouble in the lobby or between rounds does not count), never once the card is gone (Next dealt), and at most once per app version (an ask from a build not identified as the App Store's, such as TestFlight, does not use it up) (`reviewPrompt.ts`, its counts in the native store that the hosted and bundled pages share). No prompt, text or control of ours comes before or with it (guideline 5.6.1); Apple may show nothing. No new surface: the sheet is Apple's.
5. The guest line "Playing as a guest · Sign in to be ranked" is gone (Jerry 2026-12-23, "Home, tidier"). On the
   website the guest's chip says "Guest · unranked" while Ranked is chosen (游客 · 不计排位 / 訪客 · 不計排位) and
   "Guest" on Casual, and Sign in leads the foot row. The app never says Guest or unranked, and its Play tab has no
   Sign in: Me and the name chip have it.

## Simplifications approved (Jerry 2026-11-14, "Yes for all the simplification paths")
1. **One invite path.** One link kind, `?code=`, opens Play with the Join panel for that table, and so
   does every code typed in the code box (Jerry 2026-11-15), a game in progress too: its title
   ("Join Jerry"), the seats with yours glowing, Join and Not now. You glow in the seat Join takes: in a
   room the first bot seat (else a dropped player's), and tapping another bot seat moves you there; at a
   queued Play table the seat its rule gives a code join (a Duo's held seat, else the first open seat,
   partner first), which no tap moves. The rest show as they stand (names with their Ready, open seats, a
   Duo's held seat as "Partner"). Nothing joins until Join is tapped. `?room=` and `?party=` links (and the iOS universal
   links) read as `?code=`; a `?name=` is dropped. A guest is never asked for a name: Join uses the random
   name the chip shows, editable there. A full table shows the same panel, "Table is full" and Join
   disabled. The seat picker (`SeatTakeover`) and the "Table is full" card are removed.
   - Taking a dropped player's seat stays an explicit choice: in the Join panel their seat reads
     "Alice (away)" (glowing when it is the seat chosen, which it is only while no bot seat is free), and
     Join on it opens the "Alice dropped out. Take their seat?" confirm first.
   - A link opened while you sit at another table shows the Leave sheet first; your own table's link
     changes nothing. The code box no longer joins a room at once: a code costs one more tap, Join, and
     you see who is there before you sit.
   - Return to your seat (Jerry 2026-11-26, flows audit simplification 1): your own table's link, its
     code typed again, or a reload takes you straight back to your seat with no Join panel, at a waiting
     table and in a game: a room seat by the device's resume token (the link waits for it; a refused
     resume goes on to the panel), a waiting-table seat by the device (its peek marks the seat `you`).
     A reload keeps the name the table shows, so nobody hears "X left the table." A Leave stays a leave:
     it forgets the seat, and a seat left by choice reads as the bot's seat under the bot's name, never
     the leaver's, in the panel, the queue's open-table offer and the round log that watching and replays
     draw (`server.listed_seat`); the live table alone names it "Bot (Alice left)".
   - Seat back after Leave (Jerry 2026-11-26, decision mocks section 4, option B): at a casual table
     reached by code or link, someone who tapped Leave gets the Join panel with their old seat glowing
     (the bot holds it meanwhile; the peek marks it `yours` and Join takes only that seat); one tap, Join,
     takes it back. Leaving was deliberate, so it is one tap, not a silent resume. Ranked tables and seats
     taken from an open table keep today's bar and cooldown: the ranked leaver's seat is not offered.
   - One step: the page peeks a code directly (`table_peek`; the old `code_lookup` → `code_kind` is
     retired), and the store in `codeJoin.ts` holds the whole join as one value.
   - An invite link pasted into the code box reads as its code (`codeFromLink` in `codes.ts`): the box holds
     four characters, so the link itself would keep only "HTTP".
   - A Join panel looks again when the page comes back (focus or visibility; a return while the socket is
     down looks once it is up): fresh seats, or, for a code that names nothing now, the panel closes with the
     one line "That game has ended." A table closed for a moment (its host claiming another seat) keeps the
     panel with Join disabled, looked at again every 2 s until it opens, when Join comes back.
   - The Join panel is a kind of the one panel (`join-code`): `fromCode` in `queue/tableModel.ts` builds it
     and `TablePanel.tsx` draws it, with the CASUAL tag on a casual table (the one queue-side panel that keeps
     its tag, since the Ranked / Casual switch shows your choice, not that table's mode) and Enter pressing Join.
3. **One identity sheet.** The name chip is the only identity control. A guest's chip opens one sheet
   (`IdentitySheet` in `components/GuestChip.tsx`, mounted once by App): "Your name", or "Sign in" when anything but the chip or Me's name row opened it, with the field and its
   dice (a new guest's name and the dice's draw are "Adjective Noun", or in a Chinese interface a mood and a
   game word, "淡定的庄家" / Traditional "機智的大王", at most six characters, `randomName.ts`; a name already
   given is never renamed when the language changes; Jerry 2026-11-26, decision mocks section 9 B), then the sign-in buttons with one line under them, "By signing in you agree to the Terms of use."
   (the sheet's only copy; App Store guideline 1.2, Jerry 2026-11-16), then Done. Every Sign in opens that same sheet: the one in the
   website Play tab's foot row, a guest's one name row on Me, the
   Leaderboard's one row "Sign in to be ranked ›" (on the website; not in the app, whose first Play makes an account that is ranked), a guest's round-end line at a ranked table (same words) (its card and its sentence on ratings are gone;
   How to play's last step says what ranked means, with "Signed in," only for someone whose rounds are not rated as they are) and a lapsed session's "Sign in to see your saved games." The top bar's separate Sign in
   is gone, and signing in closes the sheet. Over an open modal dialog (a round end, a confirm) the sheet
   is drawn inside the newest one (`modalHosts.ts`), since the browser blocks and hides anything outside
   a `showModal()` dialog; the connection notice stays above it. Signing in at a table keeps the seat: the
   socket is replaced and the seat moves to the account by its token, rated from the next round.
   - Sign in with Apple shows where it works today: the iOS app, when `nativeAuth` reports the Apple
     provider ready, above Google. The website shows Google only, until web Apple sign-in has its Services
     ID, return URL and server audience.
   - Terms of use is a page like Privacy (`support/TermsPage.tsx`, the real path `/terms`): Me lists
     "Terms of use" between Privacy policy and Support, and the sheet's line links it, keeping the typed
     name and closing the sheet. On the website Me ends that group with "On iPhone", a plain link to the
     app's App Store page (a row, not a new surface); the app does not list it. The website's Play tab
     ends, under How to play, with Apple's black "Download on the App Store" badge (Apple's artwork from
     its Marketing Tools, unmodified, 40px tall with its clear space, alt text its only copy; Jerry
     2026-11-23: "adding App Store link on site"), a plain link to the same page and gone while a table
     panel is the page; the rules pages (/rules, /rules/zh, /rules/zh-hant) carry the guides' app card under their
     quick answers and at the end instead. The app shows none of them. A tap is the `app_store_badge` tap event. Chat lines and guest names are masked by the server's word filter
     (`api/chat_filter.py`); an account's display name with a listed word is refused ("That name is not
     allowed.").
   - A signed-in player still edits their name inline in Me (`NameEditForm`, saved to the account); the
     sheet is a guest's, and since 2026-11-22 also the iOS app's own account's until it signs in (see "One
     account in the iOS app").
5. **One toast and one line above the hand.** Every message that comes and goes is the one toast
   (`components/Toast.tsx`, shown through `showToast` in `toast.ts`): one at a time, the newest replacing the
   one showing, gone after 4 s. It has one spot per layout: at the top of the page off the table; at a
   tablet or desktop table centred under the top seat, just under the header; at a phone table centred just
   above your action row, clear of the top seat's play (Jerry 2026-11-26, the 11-10 spot). An error is red and read at once
   (`aria-live="assertive"`); a notice is gold-outlined and read politely. Its sources: the server's errors
   and notices, a link's table that is gone or a code that names nothing (the lobby's error box and the line
   under the code box are gone), the queue's notices (`q-toast` is gone), a failed throw (the header notice
   and its close are gone), the engine's table messages (a declaration is not one: its tag under the
   declared cards tells it), a newcomer joining ("Mei joins next trick", once per join; the corner line is
   gone), the newcomer's own line when its seat is handed over mid-round ("You took Bot 2's seat · unranked
   this round", the one toast held until that seat's first card, then at least 4 s in all) and Coach on/off.
   - At the table, exactly one line stands between the trick and your hand (`components/HandLine.tsx`),
     highest first: why Play is disabled (a refused tap, or a play that does not follow), else the phase's
     help (declaring, burying), else the newcomer coach's cue. The phase's help and the cue are teaching and
     show only while the coach shows (the Coach switch on, or a newcomer on auto); the reason shows always.
     Online and offline, the first frame showing a new call during the countdown already includes the three-second
     reply extension. A longer remaining window stays open.
     During the declaration window with no declaration available, the same help line points to Pass until it is tapped.
     The coach points and never plays: no card in the hand is dimmed, legal or not; an idle cue pulses the
     cards that follow the lead (Jerry's no-dimming rule, 11-12). In a player's first game only (Jerry 2026-11-26,
     from the round-1 quit read: "bot move for player → no"), your own bury or play left 15 s with nothing
     chosen gets the served bot's choice selected for you, as if you had tapped those cards, and those cards
     alone are lit with the coach's gold ring (no pulse, no text, no new surface); you still press Play or Bury.
     A tap of yours during the turn stops it for that turn, a card you chose before the turn is kept, and it
     never runs on a declare, on another seat's turn or with the Coach switch off. An unsent selection survives
     a turn change with the same hand. It clears when the hand, phase, seat or table changes, including when
     a timer or bot finishes a move. After reconnect, Declare, Pass, Bury and Play wait for the new socket's
     table state. An unanswered Bury or Play retries once only for the same table, seat, phase, turn and hand,
     including the faces behind the card IDs. Ranked tables count too: a
     new player's first game may be a matched one, and this is only a selection. The first game is every round of the
     first game you sit in, to the round a team passes A (`firstGame.ts`): a browser that has seen a game end
     keeps `shengji.firstGameDone`; a browser that made the coach's plays before the table is past it; a
     signed-in account counts only at a table it reached with no rounds played, held by its code so the
     game's later rounds still count. The bot (`hintPick.ts`, the offline SmartBot on what your seat can see,
     `frameView.ts`) loads by a dynamic import only when such a turn sits idle. Each preselect is one
     anonymous `hint_preselect` tap.
     The banker's bury hand is one plain hand: kitty cards carry no mark (Jerry 11-14). The status line in the button row ("Waiting
     for Li", "Dealing cards…") is gone: the seat on turn glows and says "their turn", and the hand fills
     as it is dealt.
     A declaration made while cards are dealt already names trump: the header's trump chip shows its suit (NT for
     jokers) and the round's level, and the hand sorts the provisional trumps last as they will sit once trump is
     fixed; before any declaration the chip reads "No trump yet", never a bare "No trump" that reads as NT (Jerry 2026-12-07).
     A bot on turn is its seat's gold edge and, on desktop, one plain line of banter; the "Considering the
     next play…" line and the progress bar are gone, and that status is read to screen readers only (Jerry 11-15).
     The bury button reads "Bury (3/8)"; "Burying 10 points" is teaching and shows only while the coach shows (Jerry 11-15).
     While you bury, the declaration gives way to what would sit on it, as the trump chip in the header already names the
     declared suit: on a phone your own declaration is not drawn under your ring and Bury, which share its line, and no
     declaration is drawn under the bury help line; wider, only your own is, as the help line meets only your slot,
     and another seat's stays drawn to name who declared (Jerry 2026-11-29: the ring covered "You declared" and Bury
     sat on the declared cards). `e2e/actions.mjs` `bury_me_declared` holds the ring, Bury and the declaration's cards
     and tag apart; `bury_me_by1`..`3` keep another seat's declaration drawn and clear wider than a phone.
7. **Offline without a reload** (app only). Offline is a state of the one Play page, not a page of its own. Play on
   the greyed Play tab (no connection), the Play offline link beside How to play, and the full-screen
   connection state's "Play offline with the bots" all swap the socket to the on-device server in place
   (`conn.useLocalServer()` in `ws.ts`, through `offlineGame.startFromPlay()`) and open the same offline
   table panel ("You and 3 bots", Start, Leave) on the same Play page. During a Nearby drop the full screen
   offers Retry alone to reconnect to the same table. It cannot confirm whether the host has handed the
   seat to a bot. Leaving the table, or the game,
   swaps back to the game server in place (`conn.useGameServer()`) and the socket reconnects; with no
   network the Play tab stays offline until the network returns. Nothing reloads or navigates, except the
   app's bundled page (shown when the live site could not load at launch), which has no game server and
   loads the live site to go online.
   - The swap carries nothing across: the old socket's handlers are cut before it closes, its room,
     resume token, chat and any pending leave or reconnect are dropped (listeners get `left`), the queue
     store and the toast reset, and the on-device socket passes on only the messages its server answers
     (the queue, presence, telemetry and heartbeats go nowhere). App's fill-with-bots
     chain ends with that `left`, as does a Start cancelled before its room came back. Telemetry collects
     only online: an online page's buffered events go before it turns offline, and nothing buffered on
     either side is kept across the switch. The one exception is three counts (rounds started and
     finished on the device, and how many were nearby), kept in the app's native store and sent once
     as an `offline_digest` on the next online socket (`web/src/offlineDigest.ts`).
   - An online page in the app loads the on-device server once it is connected and idle, so Play offline
     still works after the network has gone; a browser never loads it. The separate offline page shell (`offline/server/ui.tsx`, OfflinePlay's
     whole-page component) and the `?offline=0` / `?offline=1&table=1` reloads are removed; `?offline=1`
     still opens a page offline (tests and development).

## Grammar: Us/Them are labels, sentences say we/they (Jerry 2026-11-14)
- "Us" and "Them" are labels only: team heads, HUD chips, "Them 15 / 80", "Games: Us 1 · Them 0".
- In a sentence the team is "we" or "they": "They took 35 of 80. We go up 1, to 3.", "They won the last trick: ×2, +30". A round title names the players ("You & Alice win the round"), and with no names it says "We" or "They".

## Decisions 2026-11-14 afternoon (Jerry, on the UX retro)
- Guardrails: yes, all of them. That includes moving this spec and the mocks into the repo (`docs/design/`).
- Duo: the Duo button stays and holds a partner seat; otherwise the panel is the same as Play's.
- In-game: mute, Coach and Leave live only in the overflow menu. The icon is ⋯ (decided 2026-11-14 on the simplify mock, "Yes for all the simplification paths").
  - The header, phone and desktop alike, holds game state only: Us / trump / Them levels and the points ("35/80" with a dot in the attackers' colour), then Chat and ⋯; the mode is a label at the top of ⋯. No mute, Coach, Leave, code, phase or kitty chip.
  - Partner seat on phones: in the header row's middle (Jerry 11-14, 'Player in header is fine'); a row of its own would shrink the trick cards; desktop/iPad below the header; side pills at the edges.
  - ⋯ opens one menu (`HudMenu.tsx`) in this order: the code with Invite link, Allow joiners (the opener's seat only, from the state's `opener`), then Coach, Sound, How to play, then a red Leave game that opens the one Leave sheet. The opener's controls pass to the next person when the opener leaves, in the lobby or mid-game.
- How to play's last step (Jerry 2026-11-26, decision mocks section 5 B): where you sit at no table and the socket is open, a gold "Play a practice round" deals a Casual round against Beginner bots (one `create_room` with `bot_level: "beginner"` and `start`, as Play offline's Start sends, under the same name; offline the game stays on this device) and Done goes back; anywhere else Done alone. No new game type, queue or join site.
- How to play's ten steps teach the game, in the table's own words and marks: the pictures' level chips read Us and Them as the top bar's do, the banker's team carries the crown, and an attackers' win makes them banker (no "the deal"). The app is named once, in the last step's caption: the games score, and that a full Ranked round counts toward a signed-in player's rating and Casual rounds do not (a guest and a mid-round joiner are not rated). Companions, the Collection and Watch are not in it. Step 4 names round one's banker as the engine does: the standing declaration's seat, or the first seat when no one declares. Each step is at most three sentences and fits a 375x667 phone with no scroll, the last step's two buttons included (`e2e/client.mjs` `howto-fit-*`); under 700px tall the text slots give up their fixed heights.
- Browser Back walks How to play one step at a time. The guide’s Back and Done return to the opening tab. Direct links and practice rounds go to Play.
- The winning trick stays on the empty table for up to 1.5 seconds. A new lead or deal takes its place immediately. Each touch release suppresses its own follow-up click.
- How to play over a timed game (Jerry 2026-11-26, decision mocks section 10 B): the guide opens as before, the game runs on, and while a decision is yours its header shows your move timer's ring and "Your turn" between the title and the step count. No block, no pause; Back is the way to the table. Alone with bots there is no timer, so nothing shows.
- Way back to your table (simplification 6, approved on the simplify mock): one "Your table" pill on Leaderboard and Me, in the
  top bar's end on a wide layout and at the end of the large title's row on a phone. It shows while you are queued, at a waiting
  table, in a room's panel or in a game: a dot, "Your table" ("Your game" in a game), then the bots' ring while it runs; a tap
  opens Play, which holds the panel or the game. Nothing shows when you sit nowhere. It replaces the phone's strip above the tab
  bar, the top-bar pill, the sideways phone's chip strip and "‹ Back to game"; over a game the tab pages keep the tab bars.
- One "a bot holds your seat" state (simplification 4, approved on the simplify mock): one pill at the felt's top-left, the
  connection pill's place. A dropped or backgrounded player keeps the seat for the move timer's 60 s, in every room, before
  the bot plays for them (Leave hands it over at once). It reads "Reconnecting…" while the socket is down and "A bot holds
  your seat · I'm back" once it is open; any tap or key press counts as back and sends `im_back` (the server's away and the ranked leaver cap are
  unchanged). Before the game the panel's primary is "I'm back": at a shared table that asks "still here?" (any tap also
  answers it, sending `table_here`; the status line is the countdown, "You leave the table in 0:30."), for a table open on
  another device (was "Move it here"), and when Play is refused for a game on another device (was "Return to your game").
  It replaces the separate Away pill. "Joining after this trick" stays its own pill: you are joining, not held, and its
  Leave is the way out. The signed-out "Sign in again to return to your game." line stays as it is: no I'm back can work
  without the account.
- Server merge (one Table object): yes, planned after Duo lands.
- Start rule (no auto-start alone): Jerry asked for more explanation. It goes to a mock with both variants before any decision.

## Deferred mock items (Jerry 2026-11-14: "Yea do deferred mock questions")
- **Take back a Ready.** At a waiting table, a joiner's Ready is in until it taps the button
  again: the quiet, pressed "Ready" is gold again, its ✓ goes, and the owner's "N of M ready" count drops (2026-11-26: the button no longer reads "Waiting for Alice"; the line under the title says who starts). A Duo's partner
  takes back its own tap; the owner has none. The server's `table_start {on: false}` does it.
- **Quick chat phrases.** The chat sheet shows one row of phrases first ("Hi!", "GG", "Nice!", "One more?",
  "Brb", "Thanks!", "Sorry!", "Good luck!"), then the field. The row never wraps; on a 390 px phone the last
  two or three scroll sideways into view. A tap sends the phrase's id with its wording in the sender's language,
  through the same validated, rate-limited path as a typed line, and every player reads a known phrase in their
  own language (an older client shows the sender's wording); typed lines are never translated. Nothing new is
  logged: the round log keeps the text. On the Play tab the table panel's Chat row opens chat in the shared `Sheet`
  (a bottom sheet on a phone either way round, a centred dialog from 700px); in a game chat keeps its panel on the felt (Jerry 11-15).
- **The opener moves other people.** At a waiting table, the opener taps a person (the
  seat is outlined), then an empty seat, then confirms once ("Move Alice here?", Cancel / Move). A Duo moves as one
  to a whole free team and is never split; a held partner seat is never a destination. The move takes back the
  moved person's Start, and they hear it in the one toast ("Jerry moved you to the other team."). Anyone else's
  own move to an empty seat is unchanged.
- **A table keeps its code for life.** The code a table took from its opener stays when the opener leaves (the
  next person takes the opener's controls, not the code), so every invite link keeps working while the table
  exists, and the room starts on it. The last one left alone keeps the table's code as its own.

## The iPad table: Fill (Jerry 2026-11-17: picked option B of the three iPad table mocks)
- A screen at least 810×740, touch or mouse (an iPad sideways, mini included, and 11" and 13" upright, or a desktop window; the root class
  `tablet-table` from `phoneLayout.ts`) draws the wide table sized to the screen. Below that the cross could not
  keep a six-card trick's cards at the wide table's 52 px. A sideways touch window under 740 px tall (Split View,
  Safari with its toolbar on a mini) gets the phone table instead, whose cross fits a short screen. Upright, a touch
  screen at least 744×900 (every iPad, mini included) takes the tablet table too (below). Seat panels, your name, the controls and the tags grow
  with one size token from the screen's shorter side (1 at 880×640, at most 1.5); text never drops below the reader's
  size; buttons stay at least 48 px tall.
- The hand runs edge to edge: its card comes from the screen's width (126 px on a 13" iPad sideways) and the pitch
  closes up only when the row would not fit. The banker's 33 keep one row; the card narrows until a "10" index
  clears the card over it.
- The trick cross takes its card from the hand's (91 px on a 13" iPad sideways), fitted between the top seat (with
  its "their turn" line) and your row; the side seats stand level with its centre. A play longer than four cards
  packs tighter so it never spans more than four would. Seat panels keep their card counts; a side seat ends before
  its trick slot, and a long name there ends in an ellipsis, shown whole on a long press as on the phone.
- **One row above the hand, laid out as the phone's (L2; Jerry 2026-11-26, "Desktop / tablet — L2 looks good", decision mocks section 1;
  centred 2026-11-27, "why isnt play button centered on desktop like it is on mobile?").** The action (Play, Bury, or Declare's options
  and Pass) stands centred under the trick; Clear just right of Play, and your name pill (crown, name, YOUR TURN) and the move timer
  just left of the action, outside its column, so neither moves it; the pill keeps room for a few letters of your name (a long
  one ends in an ellipsis), and three or more declarations read "♠2", "♠2 pair", "NT" after one "Declare" label, wrapping to a
  second line in the middle column when they still do not fit. The hint (an error, the coach, the phase's help) stands centred
  just above the row, out of the flow, so showing it never moves a control. A desktop window too small for the tablet table keeps the
  same row at the wide table's fixed sizes. The card sizes are unchanged
  (sized as if your name still had a row of its own); the height the one row frees goes to the cross, which stretches down into it
  (at 1440×900 the top play to your play goes from 34 px to 87 px). "Joining after this trick" stands in that row. The phone table is unchanged.
- **An iPad held upright: each play in front of its seat (L1; Jerry 2026-11-26, decision mocks section 8, option B).** Each seat
  is a one-line tag (team dot or crown, name, card count; whose turn is its gold edge), and its play lands in front of it: the
  top seat's under its tag, a side seat's under its tag at the felt's edge, yours above your row, which is L2's one row.
  Trick cards are 80 px (as an 11" iPad draws them sideways; 93 px on a 13"), the hand's card is unchanged, and the plays
  fly in from the tags. Last trick stays the control in the corner. Opening it focuses Close. Escape inside the panel
  or Close returns focus to Last trick. An outside tap dismisses it and still reaches the tapped control. Sideways iPads and every desktop window keep L2.
- The round's result dialog grows with the screen, whole (×1.15 from 1100×700, ×1.35 on a 13" iPad).
- A laptop or desktop window takes the same rule (Jerry 2026-11-25, "do we want to apply the iPad view?"): from
  810×740 the tablet table, below it the wide table at its fixed sizes. A mouse clicks a card (no slide), and the
  hover lift grows with the selected card's.
- Off the table a large desktop window (a mouse; from 1600×900, ×1.25; from 2200×1200, ×1.4) draws every page, its
  top bar and each sheet or dialog over it larger, whole, as the phone column's design; a touch screen is never zoomed.

## Blocking a player (Jerry 2026-11-17: "Yes" to keeping a mute across games)
- A long press (or a right click) on another person's seat opens its options (`OpponentActions.tsx`): Block player
  (Unblock player once blocked), Report player, Cancel. The sheet turns with the table and scrolls on short screens
  so every report reason and Cancel stay reachable. Block replaces the per-game Mute chat: the server sends you none
  of that player's chat, in this game or any later one, and marks their seat blocked in your state; the blocked player
  is not told. Unblock is the same row when they sit with you again. There is no block list elsewhere, so no new surface.

## Audit decisions 2026-11-15 (Jerry)
- **One confirm sheet.** Every "are you sure" is one `ConfirmSheet` (`components/ConfirmSheet.tsx`): a title,
  at most one line, then the cancel (focused first; Escape and the scrim also cancel) and the confirm side by side,
  rising from the bottom of a phone, a centred card at the table. A confirm that undoes something is red; one that
  is not a way out is the panel's gold. It carries the Leave sheet (`LeaveSheet.tsx` is its copy lookup), the
  opener's move ("Move Alice here?", Cancel / Move), taking a dropped player's seat ("Alice dropped out. Take their
  seat?", Cancel / Take seat), Delete account ("Delete your account?", "Your rating and games are deleted.",
  Cancel / Delete; was an inline card) and removing a saved game ("Remove this game?", Cancel / Remove; was "Tap
  again to remove"). A link opened while you sit in a Duo asks with the panel's own Duo line.
- **Saved games: one place for Continue and Replay.** A list row is one tap target that opens the game: the
  teams ("You & Alice vs Bot Wei, Bot Li"; was the table code and the other three names), the time, rounds,
  levels and today's rating change, then ›. The game's page offers Continue only on a complete record with
  both teams' levels. Incomplete records keep the per-round Replay buttons. The game-level Replay is gone
  (it opened round 1, as round 1's Replay does). Replaying a round is
  Me → Games → game → round. If the session expires, signing in reloads the same game or round
  under the new session. Changing accounts clears the previous player’s view.
- **Continue keeps one game, ranked if it was ranked** (Jerry 2026-11-19: "If it's a ranked game, I think it
  should continue as ranked. It also made a separate game."). Continue opens a new table, you in your seat
  and bots in the others, that carries on the same saved game: its rounds number on from the game's latest
  finished round, and the game's row and page cover every round, the levels and the rating change at every
  table it was played at (was a new, separate game row, always unranked). A ranked game continues as a
  ranked table under the queue's rules: rated rounds and the round-end rating line, the move timer, the
  leaver rules and the bot anchor, joins through the queue, the same Ranked chip; it is refused while the
  account plays another ranked game or waits out a queue cooldown. A casual game continues casual. A game
  still being played at a table, its own or a continuation, cannot be continued. Continue waits while you sit at
  any table or queue, a waiting table or a Duo included, so a tap never leaves one. No new surface or string.
- **A guest's Me: one row for who you are.** The row is the name with a chevron and opens the identity sheet
  (the name, and Sign in where it works); it replaces the separate Edit name and Sign in rows. The settings stay
  where they are (Jerry: "keep settings under game"); a signed-in Me is unchanged. The iOS app's own account
  keeps that one name row in place of Edit name (2026-11-22).
  Since 2026-11-24 (Jerry, App Screens Review item 13) the header itself is that row: the avatar, the name and
  "Guest" (on the website; the app calls nobody one) with the chevron at its end, one tap target that opens the same sheet, so the name shows once (the
  separate name row under it is gone). Under it the three stat tiles a ranked round fills ("rounds won",
  "levels / round", "best streak"), each a dash for now; no new words.
  Since 2026-12-23 (Jerry: "I don't see a CTA for logged out users to sign in for profile") one gold Sign in
  (登录 / 登入) stands between the name row and the numbers, for a guest and for the iOS app's own account, whose
  separate Sign in row in the settings it replaces. Under it that account reads "On this iPhone only", which its header no longer does. It opens the same identity sheet at its sign-in buttons, is gone
  once signed in, and is not drawn where the server has no sign-in or the page is offline.
- **Me's rating history (Jerry 2026-11-24, item 5):** above the stat tiles on Stats, a sparkline of the
  rating after each recent round (the stats call's `history`): one gold line, a faint fill, the latest point
  marked. Its accessible name reads "Rating over your last N rounds, from A to B". Fewer than two rounds draw
  nothing. Since 2026-12-02 (Jerry: "add some dates on x axis") a quiet date row sits under it when every
  plotted rating has a timestamp: the earliest plotted rating's date on the left (it can predate the first of
  the last 200 rounds), the latest on the right ("Today" for today), and the middle point's date centred from
  five points. Points are spaced by round, so each date sits under its own round. Without timestamps there is
  no date row, as before; the date labels are aria-hidden, and scrubbing still reads each round's date.
  Since 2026-11-24 (Jerry: "make it click and draggable to see it over time") a press and a horizontal drag
  scrub it: a guide and the dot follow the finger and one readout floats just above the chart with that
  round's rating, its change (▲/▼) and its short date ("Today" for today). Letting go, Escape or leaving
  focus returns it to rest; at rest the readout is empty, so the panel keeps no status line. A vertical drag
  still scrolls (`touch-action: pan-y`). Focused, the arrow keys, Home and End step through the points and
  the readout is announced politely. The stats call sends the last 200 rounds (`history`) with one unix
  time per point (`history_at`). No range switch yet: the window is those 200 rounds.

## One account in the iOS app (Jerry 2026-11-22: "it should only be for iOS when it's tied to a device"; "Web guests should stay the same")
The website is unchanged. In the iOS app (`Capacitor.getPlatform() === "ios"`, with the Keychain plugin), the
first online Play, Duo or Join makes the device's own account, with no Apple or Google identity, before it asks
for the table (`deviceAccount.ts`): with a secret in the Keychain it signs in with it, otherwise it makes one
(`POST /api/auth/device`) and keeps the secret there. Every launch with a secret signs in again. A refused
secret (the account was deleted or purged) is cleared and that Play goes ahead as a guest; the server's switch
off, too many attempts or no connection leave a guest exactly as today. A launch that restores the account
replaces the socket before any Play goes, so a table is never asked for under the guest's handshake. One tap is
one attempt, and identity changes run one at a time; a further tap meanwhile does nothing, and a held Play
whose mode, tab or table changed does not fire. A Keychain that cannot be read makes no account (that Play is a
guest's). A new secret the Keychain will not keep, tried twice, leaves the account signed in on the cookie, with
nothing deleted and no message; the secret is held in memory only (never in the page's storage), offered to the
Keychain again at the next Play, and no other account is made while it is owed. Every sign-in and sign-out path
(the device's, Apple, Google, a launch's restore) takes turns through its request, cookie, state and socket, so the
one asked for last is the one everything carries; credential writes, revocation and removal run on one queue. Past 6 s the tap is given
up with nothing sent ("Couldn't open a table.", the line a lost Play already gets) while the sign-in finishes on
its own; the next tap waits for it. A sign-out in the app is done only once the secret is confirmed gone from the
Keychain and the server has ended the session; otherwise it says "Sign-out failed. Try again.", the account
stays signed in, and tapping again retries. A Play, Duo or Join waits behind any sign-in or sign-out under way, a
switch between accounts included, and goes once as whoever that leaves signed in. The mock is `account_frames` in
`docs/design/mocks/core.py`.
`/api/auth/config` says whether device accounts are on (`device_accounts`) and `/api/me` whether an account is
`linked`; with them off the app is today's guest, exactly.
- **Before the first Play:** the guest chip with the name alone (no "Guest", no rating) and no Sign in.
  The account that Play makes keeps the name and the companion on the chip, typed or drawn (Jerry 2026-12-23). No two
  accounts show one name, so a name already taken gets a number ("Bold Spades 2"), as a first Apple or Google sign-in's does;
  only a name the display-name checks refuse is replaced by a server-drawn one (Chinese when the interface is: the creation
  sends its `lang`). No message either way.
- **Use before the first Play** (`DEVICE_STORE=use`, off): in the app a free companion's button says Use, not Sign in to
  use. The tap shows it in use at once, makes the app's own account by the same turns and limits as the first Play
  (`forOwnAccount`), and puts the companion in use on it, in place of the one it starts in; the latest tap wins, and a Play tapped meanwhile joins the same
  sign-in. If no account can be made nothing changes, and the stage's status line says "Couldn't save that. Try again.".
  A colour still to be won reads as it does to an account with no rounds: Use, inert, with what unlocks it. It stays Sign
  in to use on the website, with device accounts or the switch off, in an app with no Keychain (1.0.1 and older), and when who is viewing could not be read
  (they may have an account). A guest's one table, Classic Felt, is always in use, so a table never offers it. The app's
  bundled offline page has no Collection.
- **Chip:** the name and the rating, with the guest chip's pencil; a tap opens the identity sheet.
- **Play tab:** the same in all three states but for the chip; its foot is How to play · Play offline.
- **Round end:** the rating on the result line, as an account sees it; no "Sign in to be ranked".
- **Identity sheet:** the name (Done saves it on the account; a name another account shows is refused, "That
  name is taken."), one status line "On this iPhone only" ("On this iPad only" on an iPad, by the shell's device
  idiom), Sign in with Apple and Google, the Terms line, Done.
- **Me:** the header reads the rating, the all-time rank and the week's change, as every account's does (Jerry 2026-12-23: "Yes for typical player fix"); "On this iPhone only" (or iPad) stands under the gold Sign in; Stats and Games, the settings, the name row (opens the
  sheet), a "Sign in" row under it (the same sheet, at Sign in with Apple and Google, no keyboard; only when
  sign-in is configured), "Show me on the leaderboard", the help rows and Delete account; no Sign out, which would leave the
  account with no way back in. Delete clears the Keychain.
- **Me opened with no network:** a guest's Me with the settings and help rows, not "Loading…"; the app's bundled page, so it comes with a build.
- **Leaderboard:** the signed-in board: the own row in rank order, or pinned with the "new" tag.
- **Signing in with an identity that has an account:** the one `ConfirmSheet`, as a centred card over the
  sheet: "Switch to Mei?", "This device's rating is replaced.", Cancel / Switch. Switch repeats the sign-in with
  `confirm`; the other account wins, this device's games move to it, and its new device secret replaces the old
  one in the Keychain. After the switch the chip reads that account's name and rating.
- **Linked:** an account with Apple or Google is a signed-in account as before (Edit name, Sign out). Its
  Sign out also sends and clears the device secret, so the next launch does not sign it back in.
- **Reinstall:** the Keychain keeps the secret, so the same account comes back; no message.
- **The app's own domain (build 11, Jerry 2026-11-24 "a gentle re-sign-in"):** the app loads playshengji.com;
  shengji.fly.dev keeps serving older builds, and invite links on either host open the app. At launch, until a
  page at the new origin confirms the import, the shell copies the old origin's cookies (the session among them)
  and hands that page its localStorage, written where a key is unset (`OriginMove.swift`, `originMove.ts`), so
  the name, settings and seats stay; no message. After the confirmation nothing is copied again.
  If the old origin was signed in and the app still settles signed out, the one identity sheet opens once at
  Sign in; no new surface or copy.

## Buying on the app's own account (Jerry 2026-12-23, approving the mock; `DEVICE_STORE=buy`, off)

Surfaces added: 0. Strings added: one, "Sign in to keep it". Strings changed: one, the sentence for a purchase another
account has. Entry points: the Collection's Use, Buy and Restore purchases.

- **Buy** with Apple's price stands where Sign in to buy did, for the app's own account and before the first Play. That
  first Buy makes the account as the first Play does, and reads it again if it came without its payer token, before
  Apple's sheet opens. No account, no sheet: "Couldn't complete the purchase.". If the Keychain's account owns the item
  already, nothing is charged and Use shows.
- **An account whose payer token is not here yet** may buy but is not ready to: Buy shows and stays shut while the account is
  read again. Only when it is read and still has none, as with the switch turned off since, does it say Sign in to buy.
- **After a purchase** Use takes Buy's place, as for any account, and one quiet line stands under it on that visit only:
  "Sign in to keep it" (登录，换手机也在 / 登入後，換手機也還在). It opens the sign-in sheet that exists. No popup, nothing to
  dismiss. After that visit Me's "On this iPhone only" and Sign in are the reminder.
- **Restore purchases** asks the App Store first. Nothing found makes no account; something found makes one to hold it.
- **Restore on a new phone** moves a purchase off an account that only an old phone knows (no Apple or Google sign-in) to
  whoever restores it: Apple's signed transaction is the proof of the same Apple ID. A tap on Buy does the same when Apple
  answers that it is bought already. Nothing moves by itself (an App Store hand-over in the background never asks), one
  purchase moves at most once in 24 hours ("Couldn't restore purchases." until then), and the old phone's account, opened again, no
  longer shows it or wears it. Each purchase moves by itself: two Apple IDs on one phone restore apart.
- **Only for the player who asked.** A Buy or a Restore belongs to the account that tapped it. If somebody else signs in, or
  a sign-in is under way, the rest of a Restore is dropped, and a purchase just paid for goes to its payer. Each request
  names the account it was sent for by its payer token, and the server settles nothing under another session; until the page
  has that token it hands nothing over. A tap given up after 6 s sends nothing later.
- **A suspended account's purchase** can be restored on another account (Jerry 2026-12-23: yes), when it is one only a phone
  knows, by the same rule: Apple's record proves who paid. The suspended account itself restores nothing, and a suspended
  account with an Apple or Google sign-in keeps what it has, as any signed-in account does.
- **The gifted Winter Pines** goes with a purchase that moves (Jerry 2026-12-23: "Yes for restore"), by the rule linking
  uses: one gift, seen if either had seen it. It moves back the same way and never becomes two. **Someone whose only item
  is the gift cannot restore it on a new phone:** Apple has no record of a gift, so there is nothing to prove the same Apple ID. The old phone keeps it, and
  signing in there is what carries it.
- **A purchase a signed-in account has** never moves: "Sign in to the account that has your purchases."
  (请登录已有这些购买的账号。/ 請登入已有這些購買項目的帳號。) opens the sign-in sheet. Read by an account that is itself signed in with
  Apple or Google it is a sentence only: there is no sheet to open until it signs out.
- **Signing in** carries every purchase: linked in place, or moved into the account the identity already has, also when
  that one owns the item. An Ask to Buy approved after that reaches the account signed in to.
- **Turned off again**, an account keeps and uses what it bought; only a new Buy and a Restore ask for a sign-in. An
  account holding a purchase that was not refunded is never purged for being idle.
- **Counted:** nothing new. A tap on Buy, a cancelled and a failed purchase are in the Collection's daily totals; the line's tap
  is a "sign-in opened" from the shop like any other, since a word of its own would say that this connection bought.

## Bot ladder

When enabled, the standalone web page at `/ladder` shows Beta (a gold-wash tag beside the title) and the latest public
standings. The standings, profile and Build a bot pages share the site frame the guides and rules draw (Jerry 2026-12-21, approving Fable's site nav): the 升级 mark home, the tabs Guides · Rules · Bot ladder with Bot ladder lit, Play as the page's one gold, and a footer of Play · Guides · Rules · Bot ladder and Privacy policy · Terms of use. Full-screen replay keeps the watch controls. The page runs, in order (redesigned 2026-12-29, Jerry approving the mockups): the title and its lead; Live now, the newest finished round of a game being played, which plays by itself (below), with any other live game as a scoreboard of each team's level (two shown, then Show all), which opens the game to watch; Standings; the Build a bot band; and Recent replays, ten at a time. The standings are a table (medal discs for the top three): rating, games won, rounds won and last played, with fewer than five games given as a record and no percentage. House R56 is the bot to beat: its row is tinted, a sentence beside the heading names who is clearly ahead of it, and from 1000px wide each rating's 95% range is drawn against R56's line. A phone draws no range and gives it in numbers, "1079 ± 20" (Jerry: "for mobile, just show CI with numbers"). New bots
follow the ranked field in a group of their own, without a rank. Ranks follow the rating alone (Jerry 2026-12-31, from the low end of the range), and the line under the table says bots whose ranges overlap may be too close to call. A load that fails is asked for again after 5 seconds, then less often, up to once a minute. Below it one line links the tech report at `/report` (`/zh/report` when the page is in Chinese), self-contained pages imported by `web/scripts/import_report.ts` with only a link home and an English · 中文 switch. Whole-number ratings show the
95% interval half-width. Fixed anchors omit it. Recent games link
to the finished game list. The standings always list the house bots the server seats, and only those (a retired house bot, or a bot an operator hides, keeps its page and replays), even
before any rating update: the fixed anchors (R56, Standard) ranked at their pinned ratings, any other
(Random, Heuristic) New with "—" for its rating until an update includes it. A bot name opens
`/ladder/bots/<id>` which opens with where the bot stands against House R56 (clearly ahead, too close to call or behind, with its range) or, for a new bot, its rounds and partners toward a rank; then rank, rating, games won, rounds won and time per move (what the server sees over its last 10 games, the network included; house bots have none) (a forfeited game has no winner and counts as neither, nor does a game the bot sat on both sides of), and any game it is playing. Below come Compare with, a menu of every bot it has met, which opens `/ladder/bots/<id>?vs=<id>` (Jerry 2026-12-31): the two side by side, then the first one's record against and beside the second and their latest ten meetings; Opponents and Partners, two tabs of one table with games and rounds won against or beside each bot, sorted by its column heads or, on a phone, a Sort by menu; games won over time from the fifth game, split by the strength of the opponents, and the daily rating from the seventh day, spaced by date; and finished replays last. A house bot's page adds one line
under the title saying what it is (R56 the app's Advanced level, Standard the app's Standard level,
Heuristic a hand-written rules bot, Random a random legal move). Its round total, like the board's, rises as each round ends (Jerry 2026-12-21: "list a new bot at end of each round"): a new bot joins the board, marked New with no rating, after its first round, while placement counts rounds in finished games and ratings move at the next fit. Forfeited
rated games show only the count before the first forfeit and keep the full replay.
On the standings and bot profile, a finished game excluded after a house bot fallback names that reason in its rating status.
The public placement and history feeds add progress toward 300 rounds
and two partners, a playing indicator and daily UTC ratings. The builder guide distinguishes a provisional rating from the first rank. R56 and Standard have fixed ratings. Narrow rows wrap house names so the policy stays visible. Replay rows wrap long handles. Only an explicit ladder_disabled response hides the page. A temporary outage keeps navigation and the existing load error. An active game exposes no
cards. The lit Bot ladder tab returns to the standings. Under the title, one sentence says what the ladder
is (an open ladder for Sheng Ji bots, with public results and replays; since 2026-12-21 the purpose and how-it-runs sentences are cut, and the Build a bot page says the rest), and since 2026-12-22 (Jerry: "for bot ladder, can we make sure we have SEO for it too") a second one names the three steps to join and links the guide to building a bot, in the reader's language. Build a bot opens `/ladder/start`. The replays are grouped rows (both teams, the winners in bold with a green Won mark, then the date and rounds, a chevron); on a bot's own page each row starts with Won or Lost for that bot in place of the mark.
From 1000px wide (Jerry 2026-12-21: "can we leverage more width?") the opponents table gains its column heads and a bar of games won and lost, and the
Build a bot page's AI prompt and links take a rail on the right.
`/ladder/start` (Build a bot, Beta, the Bot ladder tab lit) is the one page that says how to
build a bot, in the same frame: a lead, Get
the code on GitHub, a copyable prompt for a coding agent (Copy on its title line), then numbered steps (set up, write, test
offline; then, under Join the ladder and its line "Bots aren't uploaded: yours runs on your computer and
connects to the ladder over the API.", register, play, check status) whose commands are the open-shengji README's own, each in a well that scrolls sideways and never wraps, with
Copy on the step's title line and a one-line note, then Updates (what changed for bot makers, by day, newest first), and links to the repo, SPEC.md and the fair-play rules. It says the
bot runs on the builder's own machine and must stay running. Registration and play happen in that
repo's command line; no page registers a bot or opens a live table, and the page adds no dialog,
sheet or timer. Without JavaScript the standings page shows its heading, lead, standings and links as the server wrote them, any other ladder page its heading, and each a Build a bot link, in each language, to that README. Opened inside the iOS app, any `/ladder` page goes to `/` (the app shows no ladder or guides).

**Live now** (Jerry 2026-12-31, approving the mockup) shows one live game a round behind, a ranked game before an exhibition; its heading names the round and links to the game. On the felt each seat is a one-line name (its team's dot, ♛ for the banker, a gold edge on its turn, a phone cuts a long name) beside the cards it played; the winning cards are ringed and the points they took follow the name. Under the felt, all four hands sit in a box each, by suit with trumps first and pairs on one tile (two by two on a phone with partners in one column, four across from 700px); then the attackers' points toward 80, a timeline to drag with a mark where each trick's points were won, and Previous trick, Pause, Next trick, speed (the watch player's own, at the watch player's pace) and Share, which copies the replay's link at this trick (`/ladder/games/<game>/<round>#t<trick>`). Beside it from 1000px, below it on narrower screens: Race to ace (each team's level) and Trick by trick (winner, winning cards and points; a tap goes there). A finished round's result stays 5 seconds, then the game's newest finished round plays, its last round once it has ended, then another game. Paused, it stays on its round; with Reduce Motion it starts paused. If no round can be read, or none has finished, every live game is a scoreboard.

## Ladder game replays

With the ladder enabled, web visitors at `/ladder/games/<game>` see the ladder's site frame (Bot ladder lit; Beta stays on the standings and Build a bot titles only), Replay or, during the game, Live with a Watch live button, the two teams with the level each is on,
the rounds each won and a green Won mark on the game's winners; once it is over, Key moments (most levels gained, biggest trick, the round that ended nearest 80, each opening its replay there) and By player (tricks and points each won) (Jerry 2026-12-31); and a link per finished round, newest first (Jerry 2026-12-29), showing trump, banker and a column per team: Won in green with the levels gained (no number for zero), or Lost. A round opens at
`/ladder/games/<game>/<round>` in the watch player, at its start or at the trick a shared link names (`#t<trick>`). Live or replay, a bots' game has one view, All hands below, with ✕ to leave and no single seat to switch to (Jerry 2026-12-31: "we should consolidate one spectate view"). The round card advances within that game
after the usual hold or on Next round. The final card stays. Leave returns to the list.
No live spectator session, human queue, native entry or lobby link.
Games from earlier server versions stay listed; a round opens only if playing its log again gives the recorded result.
Every ladder page has its own tab title (a bot's name, a replay's teams or round), description, preview tags and canonical link, written by the server.
Search may keep the standings (`/ladder`, in the sitemap) and the bot guide (`/guides/build-a-sheng-ji-bot`, which is also the ladder's Chinese landing page, since `/ladder` has one address for every language). The guide copies as Markdown for an AI coding tool, whole or one code block at a time. `/ladder/start`, bot pages and replays stay out: the guide covers the first, a replay is a list of rounds, and a bot page is a few numbers. Bot pages may be let in once at least 20 bots that are not ours are ranked, and then only a ranked bot's page.
A forfeit ends the game at once, with no winner; the list names who forfeited, and the last finished round has no Next round.

## Watching a table (Jerry 2026-11-26: "The spectate flow looks great in the video, let's build it")
Behind the server's `SPECTATE_ENABLED`, or for the accounts its `SPECTATE_ACCOUNTS` lists (a tester before
everyone; such an account may watch any live table); for anyone else nothing below shows. The way in is the one line under
Play (section 2): "3 playing ranked ›" when a live table can be watched, and one tap goes to a table the server
picks (the mode the line names first, then the table furthest into its game), with no list. With no
live table to watch and a replay to show, the line is "Watch a replay ›" (看回放 ›). A replay (always a ranked round) names a player only if the leaderboard shows them (Jerry 2026-11-26: "For
ranked, we don't need to anonymize spectate", then "only if that player is shown on the leaderboard"); a guest or an
account not on it is Player 1–4 (玩家 1–4), and bots keep their names. Its strip says Replay (回放), not a round
number. A watcher sees the table's last FINISHED round, one round behind: it never opens the table's socket.
The top-left strip of a live table says so: "Round 4 · previous round" (第 4 局 · 上一局), after the eye and the
table's watcher count (watchers see a count, never names); a replay shows neither. Each team's level follows, beside a dot in its team's colour, on live tables and replays alike (Jerry 2026-12-29:
"we should also show what level they are on for the match and in spectate"). A phone's says "Previous round"
(上一局) and ends before the top seat's name: under 800 px between the table's safe areas it leaves out the eye, a ladder replay's Beta and the "/80", and
under 740 px the count too.

The players are told who watches (Jerry 2026-11-27, on the watchers mock: "Who's watching should be toast"). While
anyone watches, an eye with the count (👁 3, 3 watching / 3 人观战 / 3 人觀戰 to a screen reader) sits just left of ⋯
in the strip, phone and iPad alike, live with each state frame and gone at zero; it adds no line and no menu row.
As watchers start watching, the players get the one table toast: "Mei is watching" (Mei 在观战 / Mei 在觀戰) for a
leaderboard-listed account, "Someone is watching" (有人在观战 / 有人在觀戰) for a guest or an unlisted one; the
server tells at most one toast per table each 30 s, and the watchers who arrive in between come as one: "Mei and 2
others are watching" (Mei 等 3 人在观战), or "3 people are watching" (3 人在观战) with nobody listed. A tap on the eye
shows the same toast for who watches now. Nothing is told as watchers leave, and a toast told before the table was
on screen, or while a player's connection was away, is never told late. A watcher stays counted for as long as its
watch screen is in the foreground, reading the table every 15 s through the round's playback. A watcher is named only by the leaderboard rule a replay uses; its account id never
leaves the server, and what it sees is unchanged: the previous round only. A listed watcher's companion portrait leads
its toast while the player's Show companions at the table is on; with it off the words stay and no portrait shows.

Home's felt brings yours (Jerry 2026-11-28: "Can we add companion to this home board too"; then "Make sure it avoids the
other active elements of cards and text"; then "Home felt moved but it's stuck in the bottom right corner" and "they can
walk under / over cards but just not stay there"). On the Play tab's moving picture your own companion stands by your
hand, the table's figure in its colourway at about its seat's size, drawn beneath the cards: they fly over it as it
walks, it never covers a hand, and it never stops where a played card lies or the win tag shows (a felt with no such
ground at that size draws it a step smaller, else none), measured off the felt as it is laid out. Its spot is beside
your hand, below the middle. At rest it takes the Collection stage's calm moments in turn (a stroll about its spot, its habit, and a store
character's trail and cue; no burst or shower comes by itself); a tap on it hops it, or plays a store character's
special with its accent, and a tap anywhere on the felt walks it there round the hands, or to the nearest place it
may stand, and back to its spot 3 s after it stands. Nothing of it moves while the felt is out of view or the page is hidden, its pieces take the table's device
tier, and under Reduce Motion it stands still. It is drawn exactly where the table would draw yours: Show companions
at the table off, or the Collection off for the account, draws none. No surface, control or string is added
(`companion/HomeCompanion.tsx` in `components/LobbyPreview.tsx`).

Companions come along (Jerry 2026-11-27: "Do each companion is by hand and spectate brings theirs"). On the watch
screen each person's companion stands at their seat as at the table, in the look they wore as that round began; a
"Player N" seat of a replay is the default red Tractor, so a look never tells who a masked player is, and a bot has
none. No player's companion is tagged You or takes a tap, and skips in either direction and seat changes stay quiet.
Figures turn with the seats. At 2× they keep hops, cheers and tractor hops while skipping big jumps and droops.
The kitty capture can still play after the end card closes. A new table starts fresh. The watcher's own companion (Jerry 2026-11-27: "can it follow same movements as in game") moves
as yours does at the table: it starts just left of the watcher's controls inside the safe area (never under the
Dynamic Island), a tap on the felt walks it there at the table's pace, it wanders, fidgets and steps aside when
covered, a tap on it plays its special, and under Reduce Motion it stands still. It is tagged You (你) and cheers a
trick worth 10 points or more as it plays, at most once each 4 s; it is drawn on the watcher's screen only, never on
the players' felt. Me → Settings → Show companions at the table off, or the
Collection off for the account, draws none of them. No surface, message type or string is added. The watch screen is the table (`watch/WatchScreen.tsx` draws the table's own seats,
trick and hand read-only), turned landscape as a game is: four tabs (team dot, crown, name, cards left; the
selected one filled) in table order from the seat it lands behind, the banker; a tab turns the table to that
player (cards and seats travel about 0.5 s, a fade under Reduce Motion) and docks their hand in the game's order.
The round opens with the banker's bury (the eight cards rise and leave into the kitty); the next play's cards rise
before they land, at a steady rhythm. The top-left strip is the game's own (round label, trump, points). At top right a live table keeps ⋯ with Next
table and Leave; a replay, which has only Leave there, draws one ✕ in its place instead (named Leave, 离开 / 離開),
and one tap leaves (Jerry 2026-11-27: "Spectate leave feels clunky"). Next table starts playback at another live table
even when the old one was paused. It visits every
table in turn and round again (Jerry 2026-11-28: "The next table for spectate just rotates across same table"); with
no other table it keeps the one on screen as it was, including pause, beat and seat, and never turns to a replay of it. The eye's
count is people: a watcher who leaves stops counting at once, and one who comes back in the same tab or app session
counts once (Jerry 2026-11-28: "I joined and left, how does it count me"). Entering a watch adds one history entry at
the Play tab's own address, so the browser's back and the iOS app's left-edge swipe (on while watching, off only
at a game) leave it too, and so does Escape when nothing is open over the table (the menu, the kitty peek and the
round end card each close first). Every way out lands on the Play tab with its presence line; no surface is added. One row above the hand holds the transport pill (previous
trick, play/pause, next trick, speed 0.5×/1×/2×, remembered on this device; it steps whole tricks inside the
finished round only), the four tabs centred, and the kitty; the trick cross keeps clear of that row as it does of
a player's buttons. The transport, seat tabs and kitty buttons answer the tap on release, even when
WebKit delays the click while cards move. The watcher's hand is drawn at the bury's size throughout, so nothing moves when the bury
ends. On the iPad the row and the hand stack, centred, the hand no wider than the screen.
**All hands** (Jerry 2026-12-31, approving the mockup), four small squares beside ⋯ or ✕ at the top right (四家手牌), swaps the one seat's view for all four: a smaller felt with
each player on the side they already sit, a name and the cards they played, the winning cards ringed; a box per hand by suit, trumps first and pairs on one tile, the next to play edged gold; and the tricks, each with its winner,
winning cards and points, where a tap goes to that trick. A phone shows Hands or Tricks (手牌 / 逐轮), one at a time; a larger screen shows both, at the felt's right, or under it when held upright. Under the felt are the same transport and a
timeline to drag, marked where points were won, and on a ladder replay Share, which copies the link to the trick on the table; a people's table has no public page, so no Share. ✕ or Escape closes it back to the one seat, and it stays as left on this device. No companions
stand on the smaller felt. Its pace is slower than the one seat's, with four hands to read: at 1× 0.8 s for the cards to rise,
0.8 s for the play and 2 s on a finished trick, about 7.5 s a trick (Jerry 2026-12-31: "the default pace for replay is a bit too fast"). A small kitty stack
beside the tabs, or in the smaller felt's corner, opens the kitty peek, the one surface added: the eight
buried cards. Tab stays inside. Close, a backdrop tap or Escape returns focus to Kitty.
Stepping to another trick or reaching the round end clears the peek. The round end is the game's own card (Details shows the kitty and the last
trick) with the watcher's buttons: Take a seat (a casual table seating joiners: the code's own Join) or Play (a
ranked table: the queue's Play), and Leave; under it the one line "Round N in play" until that round finishes,
then its replay plays.

The watcher's round end closes from its backdrop (Jerry 2026-11-26, red team item 9: "tapping outside the card
closes it"): a tap outside the card, or Escape, takes it away so the transport is reachable and Previous trick
steps back into the last trick; the card comes back whenever playback reaches the round end again. Only the
watcher's card does this; a player's round end still waits for Next or Leave.

"Nobody is playing right now" is said only when the server says nobody is (its 404). A read it refuses (429), a
server error, no network or a round that cannot be drawn is tried once more after 1.5 s; a second failure lands on the Play tab with the one
toast "Couldn't open a table" (没能打开牌桌 / 沒能打開牌桌), and no surface is added. A Next table that fails
keeps the table on screen.

## Collection and companions (Jerry 2026-11-26: "I like the Collection tab. Can we first build it with the default Tractor… do the character building with the Tractor first, before the store"; "let's add more colour schemes for free too")

- **Behind an allowlist first** (Jerry 2026-11-26: he tries it before anyone else sees it): the Collection tab,
  its pill, every portrait, the companions at the table and the unlock dot draw only for a viewer whose
  `/api/me` says `features.collection` (an account listed in the `COLLECTION_ACCOUNTS` secret), or for everyone
  when `COLLECTION_ENABLED=1` (`/api/auth/config` `collection`). Everyone else, guests and offline/Nearby
  included, sees the three tabs and the initials. `PUT /api/me/look` is 404 for an account not shown it. The
  look still travels on seats and leaderboard rows, and only a viewer shown the Collection draws it.
- **A person's picture is their companion's portrait** wherever a person is shown: the leaderboard rows, the Me
  header, the account chip, the Me tab icon, the waiting-table seats, the seat labels at the table, the round-end
  title and chat lines. A bot keeps its initial (or no picture where it had none). The only ring on a
  portrait is its player's board's (Rings, under Table boards). The portrait replaces the Google picture too, so every player looks the same way to everyone.
- **The Collection tab** (收藏 in Chinese; Jerry 2026-12-23: "yes for chinese ones", in place of
  2026-11-26's 伙伴, since it holds tables too; 伙伴 / 夥伴 is its Companions tab alone; the gamer words 装备 and 待机 are gone, the button reading 使用 / 使用中) is the third of four, its icon four
  small tiles with one filled when selected. It is one page (Jerry 2026-11-27: "clicking a character should just
  change the top character above the tiles instead of a new page"; before, design B's grid opened a separate
  character page). At the top, the **stage**: the selected character (the one in use until a tile is tapped) on
  a corner of felt, cycling through its moves by itself while on screen (idle, hop, cheer, its special, a short
  sleep, each move for its own animation's length; Jerry 2026-11-26: "all the animations there like the mock"), a
  tap playing its special from its start, still under Reduce Motion (a tap shows the special drawn still). Under
  it, one row of four chips (Jerry 2026-11-27: "yea lets add them", reversing the cut of state chips; then "I don't
  think we need Try on table. And we can have 1-2 rows of actions- we don't need all"): **Hop · Cheer · Big play ·
  the special by name** (跳一跳 · 欢呼 · 大牌; Wheelie, Steamer pop, Flutter, Loop; Horn butt and Bamboo bite for
  the store's). Big play is the table's two-bounce jump (see At the table below) with the figure cheering
  throughout, its jump, and on a stage shorter still its growth, lowered only as far as the stage's own height
  needs, Reduce Motion's still pose included. Each chip plays its move once before the cycle resumes, the special's
  chip the same as a tap on the figure (either ends a move still playing), each drawn still under Reduce Motion.
  On a short phone held upright (an iPhone SE) the companions' stage is 114 px and its figure 76, so with the Companions and
  Tables tabs over it two rows of colours and the one button stand above the tab bar on the first view, for every companion.
  The row is one line on every phone, the iPhone SE included; its chips are labels only. Sleep, Ready, Watch and
  Try on your table are cut from the stage (the table keeps its own Ready and Watch). Then its colour
  swatches (56 px, four in a row on a phone), one status line and the one button. The status line names the
  colour, then says how an owned look was got (Jerry 2026-11-27: "It should say how we got the skin like 'achieved
  through x ranked wins' or 'purchased on x date'"; 2026-11-28: "Can we show both how earned is and what name is"),
  "<colour> · <how>": a Tractor colour won, the count that unlocked it ("Lantern orange · 25 ranked rounds won",
  灯笼橙 · 赢 25 局排位); a store companion, the date it was bought in the viewer's own date format, the year only when
  it is not this one ("Russet · Purchased Nov 27", 水墨 · 11月27日购买; `/api/me` `purchased_on`, a date only); one given
  to the account (`STORE_COMP_ACCOUNTS`, `/api/me` `gifts`) and not bought, "Lacquer red · Gift" (赠送, 贈送). A look
  free from the start names what is shown ("Bun · Taro"), with no "Free": every free look in Yours is free, so the
  word adds nothing. A look worn from before its count was reached names it too. A locked look's line is only
  what unlocks it ("Win 50 ranked rounds to unlock · 30 of 50"), which with a colour's name before it was cut at both
  ends on a phone (Jerry 2026-12-23). The line never wraps: at 320 px a
  colour's name gives way to an ellipsis first. Then **Yours** (the page has no switch; Show companions at the table is in Me's settings), the free companions and the ones bought, as tiles idling on felt
  with their names and a tick on the one in use, ordered by last use (Jerry 2026-11-27: "for yours, can we order by
  last used?"): the one in use first, then the others by when one of their looks was last put in use (the server
  keeps it per look, `/api/me` `recent_looks`), then those never used in Collection order; then, where the store can sell, **More companions**, the store's
  unowned characters with StoreKit's own price. When all are owned, the empty group disappears. Restore purchases stays last.
  Where it cannot, **Coming soon** (即将推出 / 即將推出; Jerry 2026-11-27: "show coming soon section? even if we dont
  say shop or have a price"), the store's characters not owned as muted tiles with no price, no Buy and no store
  wording, a selected one live on the stage (its moves cycle, a tap plays its special) with the one status line
  Coming soon and no button, no colours and no move chips. Two tiles across on a phone, three or four on a wide layout. A tap on a tile selects it into the stage in place:
  the stage crossfades to it (no motion under Reduce Motion), a gold ring marks the selected tile while the tick
  stays on the one in use, and the page scrolls back up to the stage on a phone, a tablet and a desktop alike (Jerry 2026-11-28: "ipad colection click on grid doesnt scroll to top"), on every tap, the tile already selected included, after the stage has changed and with any fling stopped first (Jerry 2026-11-27: "sometimes clickign lower unit doesnt scroll to top"). There is no character page, no
  back and no edge swipe. A link to `#/collection/<kind>` selects that character and puts the plain address in
  its place (no history entry); while the account loads or the store's check is out for a store character it
  waits, and one the viewer may not see leaves the one in use on the stage; a store character the viewer cannot buy
  opens as Coming soon. A selected character that goes away gives the stage back to the one in use; a store
  character the viewer can no longer buy (a refund, another account, the store turned off) stays on the stage as
  Coming soon. Each character
  appears once: buying one sends its tile up into Yours. No Shop segment, button or page, no leaderboard row.
- **Close-up · In game** (近景 · 牌局中, the same two words and place as a table's; Jerry 2026-12-23: "It's a bit awk to
  name the companion zoom table when we have a tables tab right above"; before, Stage · Table; Jerry 2026-11-28 took the mock's option 2, "your corner at 1:1": "table can be
  corner in option 2 but we don't need to show cards or bot name tag - the switch looks good"): the app's
  segmented control centred under the stage, labels only. Each visit opens on Close-up (Jerry 2026-11-28: "Collection
  should also default to stage rather than be stuck on table"), and the choice lasts the visit across tile taps. In game draws the selected companion as a table draws yours: the table's own felt and its own layer of
  companions (`TableCompanions`) on a fixture seat, centred across the felt (Jerry 2026-11-28: "For collection on
  table, start it on center"; its home, where it rests and a tap under the middle walks it back to) at the size a
  table seats yours on that screen (a phone's, or a tablet's and a desktop window's), tagged You, with no cards, no nameplate, no score
  strip and nobody else's. The chips play the table's moves (Hop, Cheer, Big play; the special's chip is a tap on
  it), a tap on the felt walks it as at the table and, after 3 s there, back to its home (the preview keeps no
  tapped home), and a tile tap seats it again so it comes in its own way. It takes no safe-area insets: the
  felt sits inside a scrolling page, so a tile tapped with the stage scrolled under the status bar still seats it.
  A moving figure has room past its square (a quarter of its size above, 15% each side) so a special drawn over
  its head is never cut at its move box. A switch keeps the character and draws the other view settled. It is a
  mode of the stage, not a surface.
- **One rule for taps:** a tap on a companion or a colour only shows it (the gold ring is "looking at"); the one
  button puts it in use: Use, In use (inert), for a locked Tractor colour Use (inert, one size) with what unlocks
  it on the stage's status line ("Win 25 ranked rounds to unlock · 3 of 25", "Win a ranked round to unlock"; a guest too, since signing in unlocks no colour), for
  a guest Sign in to use on any other, which opens the
  identity sheet (in the app Use, once "Use before the first Play" is on), and for a store character not owned Buy with StoreKit's price. An unpriced character stays in Coming soon until pricing arrives. A tick marks the companion and the colour in use. A guest's own counts are none.
- **The store** (store plumbing, behind `features.store`: the Collection allowlist plus `STORE_ENABLED=1`, or
  for testing purchases before launch, the accounts listed in the `STORE_ACCOUNTS` secret):
  Restore purchases shows only in an app build with the StoreKit plugin, to an account the
  store is on for, off the China mainland storefront. More companions shows there too, and both show in the app to someone signed
  out (Jerry 2026-12-23: "For logged out users, it says coming soon. That's wrong, we should say it's for logged in
  users"; `/api/auth/config` `store`): the same tiles and prices, with Sign in to buy, and Restore purchases, which opens the
  sign-in sheet, both as for the app's own account: whoever is shown a price, App Review too, finds the way back to what they bought beside it. The website sells nothing: there More companions has no prices and a selected one's button is Get the
  app; a guest also keeps the one Get the app row (the App Store link) under the grid. Coming soon is only for what is not on
  sale: the store off, the China mainland storefront, a product Apple gives no price. Until the storefront and the prices
  have answered, or while either cannot be read, the grid is Yours alone, with no Restore before the storefront is known;
  both are asked for again on a doubling wait (2 s to 30 s), on reconnecting and on a pull to refresh. More companions waits for StoreKit's
  prices: a store character StoreKit did not price sits under Coming soon (never a Buy with no price), with no price
  at all the grid is Yours then Coming soon with Restore purchases still under it (Restore follows the storefront
  and the account, not the prices), and while any store character is unpriced a pull to refresh asks StoreKit for
  every price again. Buying and restoring need an Apple or Google
  sign-in (Jerry 2026-11-26): for the app's own device account a selected store character shows the price and a
  gold Sign in to buy in the button's place, and Restore purchases opens the same identity sheet; signing in links
  the device account (its rounds and looks carry over) and leaves the player on the same page, the same character selected, where Buy now buys.
  With `DEVICE_STORE=buy` (off) the app's own account needs no sign-in ("Buying on the app's own account", below).
  A purchase is Apple's sheet, then the server verifies Apple's signed transaction, bound before the sheet opens
  to the account that pays; success is the character's cheer and the success haptic, nothing written, and Use
  takes Buy's place. Waiting for approval (Ask to Buy) and a refused purchase use the stage's one status line, a
  restore the grid's. Restore always answers there (Jerry 2026-12-23, "I didn't get anything - is that expected"): Couldn't
  restore purchases when any may pass later or Apple's list could not all be read; else, when another account holds any, where to use them, though others were
  restored; else Purchases restored, or No purchases to restore. The answer goes when the session changes. A transaction the server has not settled stays with the App Store and is delivered
  again when the Collection opens or the account signs in.
- **Table boards** (Jerry 2026-12-22: "im good to build them after your changes"; behind the `BOARDS_ACCESS` secret, off,
  so nobody sees any of this): a board is your own view of the table. It is stored on your account; the table sees the
  ring it puts round your picture, never its art or your taps on it. It draws the mat, its rail, art in the middle of the trick cross and up to four small widgets under the
  cards. Entry points touched: the Collection tab only. Surfaces added: 0. Strings under controls: 0.
  - **Collection** (as the approved mock draws it; Jerry 2026-12-22: "i thought the collection we mocked and aligned look
    like this"): with boards on, one segmented control under the title, Companions · Tables (伙伴 · 桌布). Tables is one
    rounded stage and what stands under it, Yours and More tables.
    - Both tabs are one page from the top down (Jerry 2026-12-23: "Is there a way we can have a more consistent design"):
      the stage, one height for every companion, table and view; the switch, Close-up · In game (近景 · 牌局中),
      centred under it; the chips; the profile pictures; the one line, a name and how it was got; the button. No height
      changes with the tab, the item or the view, save for a table with no picture and below the line where a buyer has a price over the button,
      and on a short phone held upright, where a companion's stage is shorter than a table's, whose felt shows whole across the width.
    - The stage shows the board with your hand on it and nothing played, a still picture (Jerry 2026-12-23: "remove the cards
      played- we can show the board with just the cards in hand"), so nothing covers the art in the middle, and there is no
      LEAD tag, Last trick button or player on turn: In game is the whole table, full width, on felt as tall
      as the stage; Close-up is its upper right corner. You sit there with your own companion, as you wear it now (Jerry
      2026-12-23: "can we load your actual companion"), and none of the other three is the same one; a guest has the Bun, and
      with companions off nobody has one. In both, on a board not owned too, a tap on a widget plays it as at the table, one
      on the middle plays the widget that moves it, and a small prop hops.
    - The chips are one for each widget (Jerry 2026-12-23: "so it's easier to know we have these widgets"): Lamp and Deck,
      Firecrackers and Lanterns, Lights and Bubble tea, Willow and Koi, Lights and Snow globe. Each plays its widget as a tap
      on it does, in the view you are in, on a board not owned or coming too. The small props have none.
    - Where a companion has its colours, a table has your own picture in the ring it comes with (Jerry 2026-12-23: "Profile
      preview should just follow what we do for companion"), a colour's size, in both views, with no words and nothing to
      tap. Where a ring does not load the picture is plain. Classic Felt has no ring, so it has no picture (Jerry 2026-12-23:
      "should we hide the profile picture preview in collection? because theres no ring"): nor a gap
      where one would be (2026-12-23, "Fix this spacing gap"): its name follows the chips, and what is under it stands higher.
    - The button is Use, In use, Buy with StoreKit's price, Sign in to buy (a guest's too), on the website Get the app, or Coming soon, which cannot be pressed and says so
      where a companion coming has no button at all.
    - Yours has the free board, Classic Felt, then those bought or given. Winter Pines is a snow globe: its
      snow lies deeper with each shake and is thrown out on the fifth. Its lights bring frost over the glass and light the
      crystal on it.
    - New Year Courtyard is a carved lacquer tray on red silk (Jerry 2026-12-23: "New year yes"). A window's lattice of light
      lies across the table, faint, and full while the lanterns are lit; the firecrackers' paper lands and stays until the next
      string or the next deal.
    - Winter Pines is a gift to every account made before one moment, and sold like the others after it (Jerry 2026-12-23:
      "gifts can be given out to players who have accounts made before the day we have the gift go out", "otherwise it can be
      3.99 in store"; the `WINTER_GIFT_AT` setting, unset, so nobody has it). Until then it is coming, dimmed with Coming soon, to
      everyone but the accounts `BOARDS_ACCESS` lists by id (`/api/me` `boards_soon`, a guest's in `/api/auth/config`), so nobody pays for what they are about
      to be given. It opens on Christmas, December 25 (Jerry 2026-12-24: "yes lets do it on christmas"; `WINTER_GIFT_FROM`), to everyone with an
      account made before December 31, and goes on sale on the 31st as planned. From then on everyone is shown Tables, on the website and in every app
      version (`soon:all` in `BOARDS_ACCESS`): one they own to use, each other sold one dimmed with Coming soon until Apple has approved it. Given once, it is theirs for good, with no Buy. `/api/me` `gift_waiting` names it until the player has
      been shown it on any device ("Winter Pines' gift", below).
    - More tables lists what is on sale, then what is coming, dimmed with Coming soon under its name. A board StoreKit has not
      priced, or that cannot be sold here, is coming, with no price. A guest has Classic Felt.
    - A tile shows the board's centre art, unlit, and in its lower right corner its own card back, as three cards (Jerry
      2026-12-23: "i like the table tiles"), and in its lower left one the widget at the table's upper right (Jerry
      2026-12-29: "show the main animation and card back together"): on Classic Felt's, its deck, with its lamp hung from the top edge (Jerry 2027-01-01). A tap selects it as before and plays the board's
      own lights and that widget once on the tile, in 1.25 s, and the cards lift (the koi there only ripple): the wreath's bulbs catch as a little snow falls, the lanterns'
      light crosses the courtyard, the neon runs round, a koi swims under the lotus as it opens, the cloud leaves the moon, the
      tea is poured, a brush crosses and the ink follows. It stays lit while it is the one on the stage. Classic Felt's is always lit: its lamp swings and
      catches again and its deck shuffles. The page goes up to the stage 0.45 s after the tap, once for several quick ones; a tap on the
      one selected plays it again and scrolls nowhere, one quick enough to come before the page has gone up included. A finger put down or a wheel turned before
      then keeps the page where the player has it. Another tile's tap stops the first at once. Nothing on a tile moves untapped,
      off the screen or on a hidden page, there is no sound, and under Reduce Motion its lights fade up in 0.2 s.
    - Teahouse, Moon Rooftop and Ink-wash Mountains are being made (Jerry 2026-12-23: "we can also use subagents to start
      coding the new designs as well"). No list, link, price or App Store request names one, to anybody, until the switch
      gives it to one account to look at: there it stands in Yours, with Use. Its ring is not sent to a table before it is on sale.
      - Moon Rooftop (Jerry 2026-12-23: "moon rooftop is also solid") is a roof ridge at night under the Mid-Autumn moon,
        with cloud over it. A tap on the rabbit on the eave, or on the moon, has it rise and look up: the cloud leaves the moon, then
        the tea, the lanterns, the mooncakes, the blossom, the ridge and the rabbit light in turn. It stays so until the next
        such tap, which brings the cloud back and puts them out; nothing in the game changes it. A tap on the osmanthus branch
        sends a gust that carries its florets across the table, under the cards, and the lanterns lean as it passes; a round
        won does the same, and the rabbit rises. The two lanterns, the tea and the mooncakes are its small props. Its rabbit is a lean
        hare in profile, nothing like the Jade Rabbit companion.
        A winning play has the same ring as on every table, with no line round it (Jerry 2026-12-23: "the dark outline is too
        strong for the cards played"); on the lit moon that ring is a deeper gold.
      - Ink-wash Mountains (Jerry 2026-12-23: "the ink wash mountains are so good") is the one pale table: a range in ink on
        paper, the paper version of the mock alone. A tap on the brush, or on the mountains, washes them away and lets three
        drops fall on the summit, from which each range spreads again, and the sun last. A tap on the seal, or a round won,
        presses the next of four prints under it: 升级, 山水, 大吉, 如意. The sun with its geese, the pine, the boat and the
        pavilion hop. No card has an outline there: its shadow and the damp under each play close its edge, and a winning or
        chosen card's ring is a darker gold. Under Reduce Motion the brush is lifted and laid back, and the print changes.
        Its two sounds are the brush lifted and carried over, and the seal pressed, 0.7 and 0.6 s (Jerry approved them, shorter).
  - **Small props** (Jerry 2026-12-23: "all the 4 props boards have. the move is just a slight jump"): the trees and the
    snowman, the oranges, envelope, blossoms and coins, the dishes, and the lily pads each hop once when tapped, 5 to 8 px
    for 0.35 s over a shadow that stays, and do nothing else. No mark says so. A widget near one is played first.
  - **At the table**: a tap on anything the board draws that plays (a widget, the middle, a small prop) plays it, for you
    alone, in every phase from the deal to the last trick, on anyone's turn and as a watcher (Jerry 2026-12-22: "If I
    click widget, it shouldn't move companion"). Only the round's result, or anything else open, stops it. Such a tap
    never moves your companion, played or too soon to play: only bare felt walks it. A card, seat, pill or control
    always wins its own tap. A widget with a control in its place moves up or down, then shrinks,
    and only with no room at all is not drawn. The art keeps its place from the deal to the round's end. Companions walk
    round the two at the top right, and may pass a prop but do not stop on one. Reduce Motion changes a widget's state
    with no motion.
  - **Classic Felt** is today's table, with the approved mock's two things: a lamp at the top edge that a tap turns
    on and off, and by the upper right corner a deck that a tap shuffles and fans. Lit, the lamp lights the middle of
    the table and the 升级 mark there glows warm; off, the middle is in shade and the mark is as faint as it was (Jerry
    2026-12-23: "can we make light brighter or cause the middle shengji text to glow"; "Yes I love look 2"). Only the
    tap moves it, and it starts off, as every table's lights do (Jerry 2026-12-23: "Yes switch off"); its Collection tile shows it lit, always. Cards, pills and layout are as they are without them. 升级 is this table's centre art, as the
    lotus is Koi Garden's (Jerry 2026-12-23: "shengji should just be like a middle part of the board similar to
    centerpiece of other boards"): painted on the felt about the centre every board's art stands about, 72 units tall
    (72 px on a phone, 115 on an 11-inch iPad), in the player's own script, and always there, from the empty table
    through the deal, declaring, burying, play and the round's end. The deck, the cards, the tags and every panel lie
    over it ("its ok for the deal card to cover teh shengji"); nothing hides, splits, moves or resizes it. Lit, the
    lamp warms it to seven tenths of its full glow; off, it is the faint mark alone. The LEAD and declaration tags
    are solid on this table at every size, so one lying on the mark reads. A Classic table without the lamp keeps the
    plain faint mark between the top play and yours. A table that draws a board never draws that plain mark, not
    while the board's art is still loading at the start of a game, so nothing gives way to the painted one at
    another size, and not under Increase Contrast, where no board is drawn and the table has no mark; one whose art
    cannot be read is the plain felt, whole and with no mark. A change of language while a table is open changes the
    painted mark's script at once and leaves the lamp as it was. The felt has a quiet, even weave (Jerry 2026-12-24, of the
    wool one: "it does feel a bit noisy with the particles", then "Let's do quiet weave") and the lamp a brass collar and
    lip ("Lamp is perfect"): the same green, with the weave pressed in at one size on every screen. Lit, the lamp's glass
    glows and the deck is warm on the lamp's side; the light comes on at once, then 升 and 级 in turn, and the lamp swings a little on its cord, the light with it, and comes to
    rest within a second and a half. Off, the mark lets go of the light last. The lamp answers the next tap as soon as
    the light has changed, as it did, and what is still playing goes on from where it is. Under Reduce Motion it changes at
    once with no swing; Increase Contrast and forced colours draw no weave. A browser that cannot draw the weave
    has the smooth felt. The home page's preview and the companions' felt are their own drawings and stay smooth. Every player has this table, so nothing on it moves unless it is tapped, in any phase.
    Whoever is shown the boards has them; the word `classic` in `BOARDS_ACCESS` gives them to everyone, guests included,
    apart from the other boards.
  - **Rings** (as the approved mock has them): a player using Winter Pines, New Year Courtyard, Night Market or Koi
    Garden has that board's ring round their picture, on their name card at the table and their seat at a waiting table;
    on your own screen your seat at a waiting table has yours. It shows which board they use. It plays once as they sit
    down and once for a round their team wins, and is otherwise still, always so under Reduce Motion. It keeps clear of
    the crown, the name and the turn colour. Before launch only players the switch covers are sent anyone's; at `all`
    everyone is, guests too. A bot, a seat its player left, a watched table and a rerun have none.
    It is also round a player's picture beside their name off the table (Jerry 2026-12-23: "i dont see my profile border in
    the leaderboard"): every leaderboard row, to the same viewers and only while its player owns the board, and your own on
    Play's name chip and Me. There it is always still, and one that does not load is simply not drawn.
    At a Nearby table each phone sends its own with its companion, so every phone there sees them, in the lobby too; an
    older version sends and shows none. The app's bundled offline page draws the board and companion you last had in
    use, everyone's rings, and Classic Felt with its lamp and deck; it has no Collection tab.
  - **Sounds** (Jerry 2026-12-23: one soft sound for each toy when you tap it, natural noises only, no bells or pings;
    behind the `BOARD_SOUNDS` secret, off; surfaces added 0, strings 0): your own tap that starts a widget's act is
    heard, at your table and in the Collection, on a board not owned too. What a widget sets off, a deal, a trick, another
    player and a watched game are silent, as is a hop. The Sound switch covers it. A voice call always wins: a toy's
    sound is quieter under one, is left out if it would take the last voice, and one that would be late is not played.
    **A round won** has one sound, the same at every table, a board on it or none (Jerry 2026-12-23: "I like zither for round won";
    surfaces added 0, strings 0): a thumb across four strings as the result opens, or a longer one for the game, once the
    voice call being made is over. A loss, a table watched, and a result found on opening the table or reconnecting are silent. With no connection the app goes by the last answer
    it was given, and one whose own store says it was never given an answer is heard (Jerry 2026-12-23: "Turn table sounds for everyone").
  - **Moving about is silent** (Jerry 2026-12-23, after hearing sounds there: "i dont like the sounds on tabs or play nav
    sorry"): no sound for a tab, a page, Play or Start. In the app, with the Haptics switch on, a page a tap opens gives a
    selection tick (another tab, How to play, a saved game and its replay, a table watched, Support, Privacy, Terms), and
    Play and Start the light one a table's piece does; one tap gives one. None for the page the app opens at, going back
    by any way, a step within a page, or a page that changes with no tap. A swipe between tabs keeps its own light tick.
  - On every table, boards or none, a tap on a played card is the card's and does not walk your companion.
  - **Answering the game**: a widget may play for a big trick or a round won, on anyone's turn, on every board but
    Classic Felt. One already playing lets such a flourish go, never playing it late; a change that lasts (lights on for
    a win, off for a new deal) is made as it ends.
  - **Koi Garden's flowers** (the lotus is the mock's "Mild", no two petals alike, turning as one flower): the koi and the willow both open and close the four lilies. What the willow opens lights from
    within, and the lotus with it; what the koi open is not lit (Jerry: "for the koi open ones, they dont need to light
    up"). The next pull or lap puts it all out.
    The table is painted (Jerry 2026-12-23: "Koi bottom"): deep, still water with one soft, uneven net of light on it, from the
    lotus out to the fish and never under the hand, a side play or a name. A tap leaves nothing new behind but what was lit:
    the lit lotus's light on the water, and two willow leaves afloat while it lasts.
  - **Teahouse** (Jerry 2026-12-23, of its mock: "i like teh tea interaction too"; still being made, shown to nobody): a
    celadon tray and bowl on a plum mat. The pot pours: the bowl fills and lights from within, the light runs out through
    the cracks in the glaze, and the cup, the aroma pair, the tea pet and the gaiwan take tea in turn, 5.2 s. It stays
    served, its steam still, through deals and tricks until the pot or the bowl is tapped again, which puts it out the way
    it came. A round your team wins pours it if it is not out. The bird flies down to the upper right cup, drinks twice and
    goes home, 5 s; the tea ripples if there is any. Under Reduce Motion the tea and its light fade in place, and the bird
    is at the cup for a moment, then home. Its three sounds are the pour, the pot set down and the wings, 0.9, 0.3 and 0.6 s (Jerry approved them, shorter).
- **The store's characters**, each in its own art with four colours and its own signature reaction: on sale, the
  Spring Lamb 小羊 (the horn butt: it crouches and backs off, charges and butts head-down in one big star, its spring petals fanning out ahead of its horns, and bounces back, 1.5 s) and the Baby Panda 熊猫宝宝 / 熊貓寶寶
  (the bamboo bite), the Lucky Cat 招财猫 / 招財貓 (beckons
  and holds a big card up over its head that turns to a suit in a flash, a new suit each time and the joker about one
  time in twelve) and the Dancing Lion 醒狮 / 醒獅 (its dance costume appears only for the dance). In 1.0.7 the Jade Rabbit 玉兔 shares a mooncake and keeps Lotus pink as its fourth colour,
  the Spirit Fox 灵狐 / 靈狐 tosses a maple leaf to light Foxfire 狐火, and the Little Dragon 小龙 / 小龍 loops above a cloud for Pearl chase 戏珠 / 戲珠. Jerry 2026-11-27 approved reworking the five that were faint or painted outside a special's room
  at the table: all seven now paint inside it, and the Lion's dance runs 2.5 s. The stage plays each reaction to its end. At the
  table they are drawn as the free companions are: still drawings on their team's pads that walk, hop, cheer and
  grow.
- **The drawings, December** (Jerry 2026-12-24 approved the before-and-after page): the Tractor, Bun, Chick and Sparrow are
  drawn again on the same silhouettes and colours (real tyres and a mudguard; folded dough and a steamer with no hole;
  down, feathered wings and feet; both of the bird's eyes on you, wing bars, its pink cheek kept, no dark cheek spot and
  no bib); the Lucky Cat has a round paw; the Dancing Lion a gold fringe, gold-rimmed eyes and a cape in two tiers. All eleven
  share a darker contact inside their soft shadow and a thicker mouth, and all but the Little Dragon, whose drawing is otherwise
  as it was, take the table's own colour on their shaded edge. The portrait beside a name is the same drawing. Names, prices and
  the room a figure takes are unchanged.
- **The moves, December** (the same page): at the table the shadow stays on the felt under a jump, shrinking and softening as
  the body rises; ears, wings, tails, the Cat's bell and the rider's hat follow a hop or a cheer and settle, where the
  drawing was swapped whole (so a cheer no longer jumps a few px in one frame); a hop crouches deeper and is in the air for more
  of the same 500 ms; a big trick lost shuts its eyes and drops its head until it shakes itself; and a stroll the other way turns
  first (180 ms, with a blink), its trail starting as much later. A turn narrows to about a third and never goes
  edge-on. The Tractor's wheels roll as far as it walks and
  stay at the angle they stopped at. A jump is played only where the table keeps the room for it, as
  before. Under Reduce Motion the loss is one still, sad drawing for a second and nothing else changes; at rest nothing new moves.
  The Collection's close-up and the home felt walk the same way, turn first and then go, with the shadow on the ground.
- **Character is every companion's; material is a store character's** (Jerry 2026-11-27: "i just want the premium
  companions to have that \"premium\" feel to make it worth the money- how about like trail of petals when walking";
  then "yea for TFT- we can apply to free companions too"; "The new premium animations are good - can we ship it").
  **Every companion**, free or bought, has its own gait at the one walking pace (the Tractor rolls, the Bun squishes,
  the Chick takes quick little steps, the Sparrow flutter-hops, the Lamb prances, the Panda waddles, the Cat prowls, the
  Lion dance-steps, the Rabbit bounds, the Fox trots and the Dragon floats. Each uses a whole number of
  steps fitted to the walk, so the pace never changes; a quick step aside keeps the plain hop), a habit of its own as
  one of its fidgets (an engine rumble, a deep breath, a peck, a head tilt, a wool shake, a slow rock, a beckoning nod,
  a mane toss; the sway where
  the habit has no room), and its own way in, once, as it is drawn onto a table already shown, its person sitting down (the fullest that
  stays clear where it stands; a table opened or reconnected into draws the other seats settled, and another seat's figure first drawn
  while the hand is dealt is simply there). **Yours comes in its own way as you first arrive at a table** (Jerry 2026-12-04:
  in the common flow a player never saw their own companion arrive), with a store character's entrance: once per table
  (room) in the tab's session, so a reload or reconnect into the same table draws it settled; a table opened
  mid-deal plays it once the hand is dealt and yours stands at rest (not on your turn, which gets ready first), never
  under the cards in flight; under Reduce Motion or on a hidden page it is skipped, not owed. Each is a transform of a box the figure
  already has. **A store character** adds its material on top, and nothing else changes for it: the turn, the watch,
  the droop, the step aside and the pace are the same for everyone, so a bought figure tells nobody more about the
  game. Its pieces are its own (the Lamb's blossom petals, the Panda's bamboo leaves, the Cat's gold-edged playing cards, one
  pip each through the four suits, the Lion's embroidered balls 绣球 with their two ribbons, the Rabbit's osmanthus, the Fox's maple leaves and the Dragon's clouds, each in its own tints), and no
  two store characters share a mark or a cue: a **trail** of two or three pieces as each hop lands (one for another
  seat's figure), behind it only (Jerry 2026-11-27: "For walking trail, the particles shouldn't be in front": every
  piece starts and lands behind the figure's middle along the way it walks, and the trail is drawn on a layer under
  the figures), part gold from team level 6, where the figures stop growing; an **idle cue** every 5 to 8 s at rest
  (a gold glint on the Lamb's horn, an ink ripple under the Panda, a card flicked up off the Cat's beckoning paw that turns over and glints, the
  Lion's mane ring pulsing twice behind its head, on the drum's two beats); a **burst** with its mark as a big play's jump
  leaves the ground (a turning blossom ring, a double ink ripple, a hand of five cards fanning open over the Cat's head with the joker in the middle, a double pulse of the Lion's scalloped mane ring, a crescent moon, foxfire or a pearl) and one piece falling beside it when the big trick
  is lost; a **shower** with its special once a won round's sheet has closed; an **entrance** with its way in (petals,
  cards or balls spiral in round it, ink blooms open under it); and a small **accent** on its special (three petals ahead of the
  horn butt, a leaf fleck off the stalk at each bite, a card dealt off the paw at each beckon, a ball kicked up at each
  of the Lion's stomps; the Cat's cards, the Panda's leaves and the Lion's balls go to both sides in turn, the
  same count as before, while the Lamb's petals stay ahead of its charge), which never takes the special's place. Pieces keep off the
  figure (Jerry 2026-11-27: "when particles bunch up like lamb special, it's harder to see"): a burst starts on a
  ring outside it and flies out in two lobes clear of its jump, a shower falls either side of it, an accent fans away
  from the body, and pieces leave one at a time. They are painted on two canvases, one under the figures and one
  over, by a loop that runs only while a piece is alive; your own figure holds 18 trail pieces at most and another
  seat's 9, a burst 11 and 5, a shower 9 and 4, an entrance 9 and 4, a cue 2, and one felt 64; a device that drops
  frames steps these down at once (half, then the mark, the glint and your own trail at one piece a hop, 4 at most),
  and back up one step after two windows in a row that support a higher tier (from the slowest, two windows fit for
  half reach half), so a phone that leaves Low Power Mode gets its pieces back. While the hand is dealt only the quiet
  pieces start (Jerry 2026-12-04 noticed none showed during the deal): the idle cue keeps its 5 to 8 s clock while the
  figure holds still, and a walk (a tap's, or one in flight as the deal begins) drops its trail; a burst, a shower or
  an entrance waits, and those in the air as the deal begins are taken off, so nothing large crosses the cards in
  flight. Nothing starts on a hidden page; with cards in play the trail and
  the cue are fainter; the watch screen uses the same pieces and frame cap as the table. Under Reduce Motion
  nothing moves, and a store character has three still pieces at its feet. The Lamb's horn butt was hard to see at
  table size (Jerry 2026-11-27: "The lamb special doesn't move that much so it's hard to see"), and the room a
  special keeps is a few units past the figure, so the charge is the table's: its figure backs off, lunges up to half
  its width the way it faces, as far as stays clear, and comes home, while the drawing acts; the Panda's bites nod
  further and tug the stalk. A shared special plays the same on every screen.
- **The Collection shows it with no words**: a store character's tile, for sale or owned, wears a foil edge with a
  sheen that crosses once as the page opens (still under Reduce Motion), and the stage plays what the table has, from the table's own moves (Jerry
  2026-11-28: "do we show all the same animations in collection? Like for bamboo special I don't see any
  particles"; "find what other animations and effects store doesn't show - we want to use what we have in the
  game"). **A tap on a tile** plays that character's way in on the stage, and a store character's entrance with it,
  once for each tap, the selected tile's too ("Clicking the premium item should also play the same entrance
  animation"); the page's first figure is drawn settled. **A tap on the stage's felt** walks it there in its own gait
  (a tap on the figure is still its special), and 3 s after it comes to a stand it walks back to the middle at the
  same pace ("tap can move but after a bit it should go back to the center"; a new tap starts the wait again; the
  table keeps a parked spot, the stage does not). **At rest in the middle** every companion takes the table's
  moments in turn, 4 s apart at least, between the stage's own poses: a stroll out (and back), its habit, ready as a
  turn arrives (the highest jump the stage has room for, held a moment, then settled), a lean to watch a card, the
  droop of a big trick lost, and for a store character a round won (its special under its shower). A store
  character's material comes with each as at the table: its trail on every walk, its cue at rest, its burst and
  mark on Big play, its accent on its special, one piece falling as it droops. Its pieces' flights are fitted to the
  felt beside the figure, so none is painted past the felt's edge at any moment (the figure is large there and the felt small; a mark stays round the figure and is drawn just small enough to fit where the figure stands by an edge), and the stage
  paints them whole on every device: it is one figure, far inside what any tier allows a table, so a device the
  table has stepped down (Low Power Mode) still sees what a store character adds. Not shown on the stage: the
  step aside (nothing covers it), a level gained and the growth and gold that come with a team's level (the stage
  has no team), and the table's sway, blink and small hop (the stage's own idle stands in). Nothing moves under
  Reduce Motion (a tap on the felt walks nothing; a store character has three still pieces at its feet) or while
  the stage is off screen. No string, control or surface is added.
- **Show companions at the table** (Jerry 2026-11-26, finding 2: one labelled switch, on by default) replaces Team ·
  Individual · Off. It is stored where the mode was (the account's `companions`, a guest's device), so an older
  client keeps working: off is off, and an older Team or Individual reads as on. It is a row of Me's settings
  (Jerry 2026-11-27, see Section 6), shown wherever the Collection is; the Collection page has no switch.
- **A first look** (Jerry 2026-11-27: "can we initialize users to a random free companion", then "How about users
  use random companion at default color"): an account that has chosen none is given one on its first `/api/me` or
  socket, stored, so every device and its invite card show the same one: a free companion (Tractor, Bun, Chick or
  Sparrow) picked uniformly and seeded by the account id, always in its default colour, its first. A stored
  look is never replaced; a refunded companion's account is given a free one again. A guest's look is drawn the same
  way from its device key, so it stays the same on that device and the table shows it too, and the app's own account
  made at the first Play starts in it; a guest still cannot
  change it (Sign in to use; in the app see "Use before the first Play").
- **The companions** (Jerry 2026-11-26: "we can start with tractor, bun, chick, sparrow"), all free from the start:
  the Tractor, now with its rider (a farm kid in a straw hat at the cab window), the Bun 包子, the Chick 小鸡 and the
  Sparrow 麻雀, four colours each beside the Tractor's eight. Hop and cheer are two different moves: hop one small
  bounce, cheer a two-beat jump through confetti. Each has a signature reaction, drawn to read at table size (Jerry
  2026-11-27: "For the tractor special, it's a bit hard to see"; he picked the wheelie): the Tractor's wheelie in
  exhaust and dust, the Bun's pop out of its steamer, the Chick's high flutter in feathers, the Sparrow's loop. Each
  paints inside the box the table keeps for a special and moves at most five pieces besides the figure. Under Reduce Motion every pose is drawn still at its peak.
- **At the table** (Jerry 2026-11-26, finding 1: "yes, have it stand by the nameplate and randomly walk around")
  each person's companion stands by their nameplate: under a side seat's, to the right of your partner's, and
  yours over the left end of your hand on a phone (Jerry 2026-11-26: it had stood by the left seat's card; beside
  your name line on a tablet), tagged You 你. On a phone that is where a full hand starts, so it holds still while
  the hand is dealt (Jerry 2026-11-27: "the jumpy feeling is from zipping around during deals": no walk on its own
  clock and no step aside while the cards arrive and fly over it; one it must make waits for the deal to end, except off
  what does not fly: your name pill and your row's controls, Declare's options among them, it steps off at once, so a deal that brings up ten options never leaves it on your name), and the banker's crown chip does not move it. Every 8 to 15 s, on its own clock, it walks a few hopping steps,
  at the tapped walk's stroll (Jerry 2026-11-27: "the random movements are too fast; it should keep consistent
  speed": half a second a figure's width, so a short walk takes less time, never a faster pace), facing the way it goes, to another spot in a small zone by the nameplate that keeps clear of the cards played
  and their LEAD / WINS labels, the hand (and a chosen card's lift), every control of your row (the clock's ring,
  the crown, Declare and its options, Bury, Play, Clear, the turn pill, the hint line), the deck and its count, chat
  bubbles, an open menu, Chat or Last trick, the HUD, the nameplates and the other companions, and never goes under
  a notch or the Dynamic Island (the screen's safe-area insets); the zone is worked out again as cards set off
  (where they will land) and as anything appears, and a companion covered (Jerry 2026-11-27: "It's fine for
  elements to be on top of companion but companion should walk up"; or a layout that moves under it) hops quickly
  aside, upward first, 0.3 to 0.5 s from where it is drawn, never jumping; one whose whole zone is covered steps
  out to the nearest clear spot and comes back when there is room, never leaving the table. A figure that stepped
  out walks back 1 s after the way back opened (something appearing elsewhere does not restart the wait; the way
  home itself blocked pauses it), and where a side seat's played cards have landed at this window size (not a
  declaration, which is in the way only while it is shown) stays out of its zone for the rest of the table, so the left and right figures are not chased
  off and back by every card their person plays; only a
  figure drawn for the first time, a hidden page or Reduce Motion is placed at once. Where
  a corner is too cramped, its companion stands on another side of its nameplate, and failing that a step smaller. It is the figure every preview shows, layer for layer, curls, ridges and every texture of its colourway drawn at every size, and nothing on it is a team's (Jerry 2026-11-28: "for the characters- i think we can just drop the team indicator- its fine to not have a blue / orange colorway - and that makes the characters alot closer to what we show as previews"; before, 2026-11-27, the table dressed each figure in a blue or orange scarf and previews drew none, which left the Lamb's bell hanging: "I think instead of scarf we need something there - it looks empty"). The Lamb wears its colourway's own scarf and the Lucky Cat its collar, the bell hanging from it, the Tractor its colour's stripe and its rider's neckerchief, and the others nothing at the neck, the same on the stage, the tiles, the portraits, the watcher's figure and the table. Which side a figure plays for still tells how it watches a play, never how it is drawn; it stands on a soft ground
  shadow; there is no team pad under it (Jerry 2026-11-27: "not very intuitive for teams", removed at the table and
  in every preview). A team's companions grow an equal step a level from 2 to the seat cap at 6 (44 to 56 px
  on a phone, 3 px a level; 60 to 76 px on a tablet, 4 px a level; the same size from 6 to A; Jerry 2026-11-26: "a
  bit small"). A level gained
  (Jerry 2026-11-26, red team finding 7) shows only once the round-end sheet has closed and the page is in view,
  never behind the sheet: each of the climbing team's companions pops from its old size past its new one (0.5 s),
  cheers, and flashes the new level's rank in a gold badge by its head (the rank alone, no words); once per level
  gained, none for a team whose level held, and a new game's levels starting over shrink the figures with no move.
  A table opened onto a result draws the settled size. A team's companions hop
  (as high as about 28% of the figure where the room above it stays clear, lower where it is short; Jerry 2026-11-27: "the hop is a bit small")
  when it takes a trick, and cheer when the trick is worth 10 points or more (Jerry may tune
  this; a cheer rises no higher than its zone keeps room for); when your team wins the round, each of its
  companions plays its signature special once the round-end
  sheet has closed (after the level-up, when there is one). They answer the game (Jerry 2026-11-27: "Do all 3
  clips"; his worry was a table that reads flat). **Ready on your turn:** as the table waits on you (your play, or
  your bury as banker) yours jumps once, as high as stays clear (26% of its height, lower where the room above is
  short), lands 17% larger with its You tag riding up, bobs three times about a second apart, then holds that size
  with nothing running until you play, when it settles back; a turn that comes round within 8 s of the last jump
  (a fast table), or to a figure at 12 moves this minute, only grows, and a trick you take is hopped first.
  **Watches the play:** as a card lands each figure turns to the seat that played it: your team's turn to face it
  and lean in (up to 8°, the largest lean that stays clear), the other team's lean without turning round, a seat
  over a figure's head stretches it up, and its own person's card moves it not at all; it stands straight again as
  the trick is collected. A figure turns at most once in 4 s, never mid-move, mid-walk or while ready, and adds a
  turn or a walk of its own only while under its share of moves this minute (8 for yours, 4 for another), so yours
  makes 6 to 8 visible moves a minute at a person's pace. **Big plays:** a trick of 20 points or more is a
  two-bounce jump for its winners (the cheer where there is no room over it) and a droop, a squash and a tip held
  about a second, for the others; a tractor led is its team's two quick hops; these are 8 s apart at least (one
  sooner is the plain cheer, and no droop), and none starts behind the round-end sheet. A kitty taken on the last
  trick plays the takers' special once the sheet has closed, with a droop for the other team when it lost the
  round. Each is a transform of a box the figure already has, and none loops. A companion sleeps while its person is away, and
  between moves fidgets once every 6 to 10 s (its clocks, for walks and fidgets, run on through the hops and specials: one due mid-move waits for it to end): a sway, a blink, a small hop and its own habit, in turn. Nothing moves while the page
  is hidden or under Reduce Motion (each stands on its home; ready is the larger size alone, watching the turn
  held, a big play the cheer drawn still, the droop held for a second, a tractor's hops nothing). A bot, and a seat its owner left, has none. They
  sit under the cards and controls.
- **Taps** (Jerry 2026-11-26: "If you tap on the board (outside of cards), the character walks there"): a tap on
  empty felt (not a card, a played trick, a seat, a button or any panel) walks your companion, facing its way, to
  the clear spot nearest the tap inside the safe area, at a stroll (Jerry 2026-11-27: "it's fun; make it go
  slower": about half a second a figure's width, 1.2 to 3 s, the pace of every walk it takes; a new tap turns it from where it is); it passes under the cards if they are in the way. That
  spot is its home for the rest of the table (Jerry 2026-11-26: "The companion shouldn't walk home, just try to
  stay in the safe zone where it was last clicked"): its walks are small ones round it, up to about a figure and a quarter either way (Jerry 2026-11-27: "i dont necessarily see the small fidgets or wander"), and when cards or a moved
  layout cover it, it hops to the nearest clear spot and that becomes its home. A new table starts it by your
  hand again. It never lands over another companion, and a walk whose straight way meets one goes round it in
  two legs; under Reduce Motion it stays at home. Taps are half a second apart at least, and a tap while the menu,
  Chat or Last trick is open (or the tap that closes one) is not one. A tap on your own companion plays its
  special, drawn up to 1.5 times larger for its length where that stays clear, at most once every 3 s; a tap in
  between answers with a small hop. Nothing else at the table changes with these taps. These two are shared
  with the table (Jerry 2026-11-27: "Yea special on tap and where I park it can be shared- yea it doesn't need to be
  perfect"): everyone else at the table sees yours play its special, and walk to the spot you parked it and stay
  there, mapped across each screen's own safe area and round its own companions, and a rejoin finds it parked
  there. Best effort, at most a special every 5 s and a parked spot a second; the idle walks, fidgets and the rest
  stay on your screen. A viewer with Show companions at the table off sees none of it, and Reduce Motion draws the
  still special and the parked spot at once.
- **Colours** are a palette swap of the one Tractor: Icon red (the default), Paddy green and Enamel blue from the
  start; the rest are won by ranked rounds won (Jerry 2026-11-26: "win 10/25/50/100", and Ink black the top;
  Jerry 2026-11-27: "it should be rounds won rather than full games won"): Imperial yellow at 10, Lantern orange
  at 25, Jade at 50, Blue and white at 100, Ink black at 1,000, the swatches in that order (a round won is a rated
  round your team won; games won count for nothing here). The server
  refuses a locked colour; a colour already in use stays in use though its count falls short, but once changed
  it is locked again until earned. A colour newly unlocked (Jerry 2026-11-26, red team finding 9) puts a small gold "New" 新 on its
  character's tile in the grid and on its swatch's top edge; selecting that character shows it on the stage. It is
  seen once its character is on the stage or the colour is put in use; the swatch keeps the mark for that visit
  until it is tapped, and an unlock a refresh brings while its character is on the stage is shown unless a colour
  there was tapped. Looks that came with a
  purchase are not marked (their tile arrives in Yours). The gold dot on the tab stays while any new colour is unseen. Seen colours are kept per account on this device;
  an account's first reading records what it has, so nothing it starts with is new.
- Offline and Nearby tables know no account, so they show the initials until the Collection is on for
  everyone; then every person there has the default portrait.
- Not yet: the store characters, the Shop, rating finishes.

## Where players heard of us (Jerry 2026-12-06: "Yea add let's how you hear about us")

With no links on TikTok or RED and no Apple search terms, installs cannot be told apart, so a new player is asked
once. One surface is added, `components/HeardSheet.tsx`: the confirm sheet's centred card (an iOS alert, not a
bottom sheet) at every width, holding the question "How did you hear about us?" (你是怎么知道我们的？ / 你是怎麼知道我們的？),
five answers stacked full width (小红书 RED, TikTok, App Store search, A friend, Other; zh 小红书 / TikTok /
App Store 搜索 / 朋友 / 其他, zh-Hant 小紅書 / App Store 搜尋) and a plain Skip (跳过 / 略過). Bare labels: no line
under the question or any answer, no free text. On the website the third answer is "Google / web search"
(Google / 网页搜索, Google / 網頁搜尋) instead of App Store search (Jerry 2026-12-06: web visitors did not come
from the App Store); the app keeps App Store search.

- **When** (Jerry 2026-12-13: "change it to when after first game"; 2026-12-15: "yea first finished round is
  good"): after the device's first completed round, the first round a new player plays at an online table to its result (a
  newcomer seated at a round end, or waiting out a handover, waits for the next result). The card
  then waits for the next time the Play tab settles (0.8 s) with no table, no queue, no link ask and no other sheet
  open, in that session or a later one. Not at a first open, and not after a round left unfinished: in its
  first-session timing (from 12-08, after any round started) it was shown 8 times and skipped all 8. Not on the
  round end: that card has its own Next round, timers at matched tables and the rating sheet's moment. Not in a page visit that asked for the App Store rating sheet (iOS, from the 2nd ranked or
  3rd casual win, never in the first session): the card waits for a later visit, so the two never stack.
- **Once:** the device is marked when the card shows, so it never asks again, answered, skipped or closed with
  the app. One tap answers and closes; Skip, Escape and a tap on the scrim are a skip.
- **Never:** offline or in a nearby game (the bundled page has no server), on a page a script drives, or after a
  first round finished offline or nearby (it settles the device unasked). A device already past its first game when
  this timing shipped, and a device asked or skipped at the earlier timing, is not asked.
- **What is kept:** a `heard` event with the answer's enum (`red`, `tiktok`, `app_store` in the app,
  `web_search` on the website, `friend`, `other`, `skip`); the server counts it as that enum and the platform alone, in its own day file with no socket id or time
  (`server/shengji/api/telemetry.py`), one per socket. A bare `heard_shown` when the card is drawn is counted the
  same way, platform alone, so the answers read against the asks.
- **Reaches the app:** it is a web feature, in the app with the next web deploy.

## Winter Pines' gift (Jerry 2026-12-23, who approved the new surface)

One surface is added, `gift/GiftSheet.tsx`, as the approved mock draws it: a wrapped box in the snow with a letter over it
("Dear Mei, Thank you for playing Sheng Ji, and happy holidays! ... The Sheng Ji team", by the name the player is shown
under), then Open. The letter lifts away, the ribbon is pulled off by its tail, the lid flies up and away with its snow, and
Winter Pines rises out of the box: "A new table: Winter Pines" (新桌布：雪夜松林). The ribbon, the lid and the inside of the box
are solids (Jerry 2026-12-23: "yes the new gift looks awesome").
A tap while it opens stands it open, and so does leaving the app or turning the phone; Reduce Motion fades. On a phone held sideways the letter is beside the box. No existing one could
carry it: the confirm sheet asks a question, and the Collection is where the gift leads.

- **When:** an account the server says one waits for (`gift_waiting`), after a round it played to its end at an online
  table in this visit, once the Play tab has been calm for 1.2 s: no table, no queue, no link ask and no other sheet.
  The install-source ask goes first, and the gift then waits for the next round played; it also waits out a visit that
  asked for the App Store rating. Never offline, in a nearby game, or for a guest.
- **Once:** the account is read again just before, and the server is told as the card shows
  (`POST /api/store/gift-seen`, with the gift's own `gift_id`, so a page left behind by another tab's sign-in marks nobody else's), so a device that reads the account
  afterwards does not show it; two that read it at the same moment both may. Where the server cannot be reached the device keeps that
  it was shown and says so at the next visit. Closing the card at any time keeps the board.
- **Its last button**, See it in Collection (去看看这张桌布 / 去看看這張桌布), opens Tables with Winter Pines selected, not in use (`#/collection/parlour`).
- **Looking at it early:** for an account `BOARDS_ACCESS` lists by id (`gift_preview`), three quick taps on Winter Pines'
  tile, once it is selected, play it. It gives nothing, tells the server nothing, and nobody else has it.
- **Heard** (Jerry 2026-12-23: "Yea keep sounds for gift"): the ribbon as its tail is taken up, then air and snow as the lid
  goes; Reduce Motion has the air alone. It goes by the tables' own switches (`BOARD_SOUNDS`, Sound) and gives way to a voice
  call. Stood open early or closed, it stops.
- Its file and pictures load only when it is about to show; if one does not arrive it waits for the next moment. Its sound
  loads while the letter is read, and one that is not there in time is left out. Nothing moves or draws once it is open.

## Main action on the right (Jerry 2026-12-08: "Can next round be on the right side", "And leave on left", "Yes flip to main button on right")
- A row of actions puts its one main action on the right and leave, cancel and other exits on the left (`VISUAL.md`, Buttons); keyboard order follows left to right.
- The table panel, online and Nearby: Leave, Keep looking or Not now on the left, the gold Start, Ready, Join, I'm back or Find a game on the right, at its own width as before. Where Join's ring does not fit one line (a sideways phone), Keep looking takes the line under Join. Enter still presses the main action.
- The name edit form: Cancel · Save. The round end: Leave game · Details · Next round. The confirm sheet already read Stay · Leave, Cancel · Confirm.

## Polish checklist (UI review)
A UI review ask walks this list after the copy rule and the flow-map row. This file, `COPY_CUTS.md` and the felt (the hand and the table, where reading a card beats a uniform press) win over any item here. Adapted from `jakubkrehel/make-interfaces-feel-better` at `6d9f2f1df10e8ce2ae1708598a73b0506fb98794` (MIT, copyright Jakub Krehel); its framework snippets, image outlines, RTL rules and shadow-for-border swap do not apply here.

The look (colour roles, type, radii, elevation, motion tokens, breakpoints) is `VISUAL.md`; read it before this list.

Tests hold the mechanical rules, so review does not restate them: `web/src/polishCss.test.ts` (no `transition: all`; every live number in its list has tabular digits; every control in its list has a press state; every listed control reaches 44px, drawn or with an inset extender, in every state its CSS draws, read from the style rules, except the named compact-chat quick phrases at about 35px), with `motionTokens.test.ts`, `chromeCss.test.ts` and `nativeFeelCss.test.ts`. A new live number or control joins that test's list. These are literal style guards; a rendered hit-test is a separate check, run in a browser when a tap area's reach is in doubt.

The reviewer judges:
- **Motivated.** Each element added helps the player orient, read state or act; the review names any of the eight smells it shows (`VISUAL.md`, "Motivated elements").
- **Motion restraint.** An action repeated every trick or every few seconds gets little or no motion; motion marks a change the player would otherwise miss.
- **A static cue beside motion.** What motion shows is also visible at rest (the counter after the pop, the ring after the pulse), so a missed frame or Reduce Motion loses nothing.
- **Reduced motion.** Every animation has a `prefers-reduced-motion` rule that removes it or cuts it to a fade.
- **No motion on first render.** Opening the app or reconnecting into a live table draws the settled state; enter motion plays only on a change. The one exception is your own companion's way in as you first arrive at a table (once per table in a session, never on a reconnect).
- **Enter and exit.** An exit is shorter and quieter than its enter (a fade or a small fixed shift, not the full travel); an open/close the player can reverse uses transitions that retarget mid-flight, not keyframes that restart.
- **Cheap loops.** A looping animation moves only `transform` or `opacity`; `will-change` lives only on an active gesture.
- **Concentric radii.** In a tight nesting, the outer radius is the inner radius plus the padding.
- **Optical alignment.** An icon beside text, a play triangle or a chevron sits where it looks centred, not where the box says.
- **Icons.** One stroke weight per control strip, matched to the adjacent text; one `currentColor` SVG recoloured per state; SVG, not emoji, on controls.
- **Text wrap.** `text-wrap: balance` on short centred titles, sheet lines and toasts; `pretty` on short body text; neither on long text.
- **One value per effect.** Press feedback reuses `.btn`'s scale or the existing dim list; durations come from the motion tokens.
- **Control sizes.** Actions are 52 tall and switches 44, radius 14, from the `--ctl-*` tokens; a new control uses them (`polishCss.test.ts`). A screen's main action is the one gold (`.btn.gold`, or a listed `.primary` main action); a second action is the raised neutral.

Findings use Severity / Location / Before / After / Why; the review also lists candidates it rejected, with the reason, and what it did not check on a device.

The declaration countdown updates inside its existing ring; passing removes it. The player move clock persists across phases and updates only its ring, low-time controls and round-end timer. Neither countdown rerenders the table or hand on each tick. Server state still resets deadlines and the move clock keeps its single five-second haptic. No surface or copy changes.
