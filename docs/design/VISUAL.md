# Visual system

Read this before any UI change: it is the one reference for how the app *looks*. Behaviour, flows and
surfaces live in `FLOWS.md`; words live in its copy rule and `COPY_CUTS.md`; guide pages' voice lives in
`GUIDE_STYLE.md`. Where this file and `FLOWS.md` disagree, `FLOWS.md` wins. The code is the source of every
value below; a cited `file:line` is where to read or change it (paths under `web/src/` unless rooted).

Two leading words carry the whole system:

- **felt**: the in-game table (`.felt`, `index.css:1312`), landscape, sized to the screen. It is the one
  place whose layout is not the phone column.
- **chrome**: everything off the felt (Play, Leaderboard, Me, sheets, menus, toasts), built as the
  **column**: the phone-portrait layout, centred and capped on wider screens.

## 1. Theme and atmosphere

A dark card room. Charcoal chrome around a green baize table, cream cards, one warm gold for the
action that matters and for "ranked". Quiet by default: a panel is a title, its seats or rows, at most
one live status line and its buttons (`FLOWS.md` "Copy rule"). Dark only: `index.html:9-10` declares
`color-scheme: dark` and `theme-color #14171e`; there is no light theme.

## 2. Color roles

All core tokens sit on `:root` in `index.css:3-62`, plus the home-page set at `index.css:5633-5642`.
Use the token; a raw hex beside an existing token is drift (see the last section).

| role | token / value | defined | notes |
|---|---|---|---|
| felt, light → dark | `--felt-1` `#35845a`, `--felt-2` `#1d5638`, `--felt-3` `#123a26` | `index.css:4-6` | one radial gradient, light at 30–40% height (`index.css:628`, `:1317`, `:4967`); `--felt-3` is the page ground at a table (`:103`) |
| chrome ground | `--chrome` `#14171e` | `:7` | body background, `theme-color` |
| home page ground | `--page` `#1b1f27` | `:5634` | Play, Leaderboard, Me |
| panel / card surface | `--panel` `#1c2129`, edge `--panel-edge` `#2b323e` | `:8-9` | `.panel` fades to `#171b22` (`:161`) |
| grouped list rows | `--grp` `#242a35`, `--grp-edge` `#333b49`, `--grp-line` 12% white | `:5635-5637` | iOS inset-grouped lists |
| raised control | `--ctl-raised` `#242a35`, edge `#3a4250` | `:57-58` | the second action (Pass, Clear, Details) |
| well (typed in / switched) | `--ctl-well` `#10131a`, edge `#2b323e` | `:59-60` | inputs, segmented tracks |
| off control | `--ctl-off` `#1f242d`, text `#7a8494` | `:61-62` | a switch's off face |
| text | `--text` `#e9ecf2` | `:10` | |
| secondary text | `--text-dim` `#9aa3b2` | `:11` | on chrome |
| secondary text on felt | `--felt-text-dim` `#b8bfca` | `:13` | `--text-dim` fails AA on felt (`a11yCss.test.ts`) |
| muted (home pages) | `--muted` `#8a929f`, `--muted-2` `#6c7585` | `:5639-5640` | |
| accent, the one gold | `--gold` `#f2c14e`, glow `--gold-soft` | `:14-15` | ranked, selection, focus ring, whose turn, the timer ring |
| gold action face | `#8a6a22` → `#6b5219`, ink `#fff3cf` | `:225-235` | `.btn.gold`; ink holds 4.5:1 |
| teams | `--team0` blue `#5b9dff`, `--team1` orange `#ff9d4d` | `:16-17` | in a game the class is the seat's team (`seat % 2`, `Table.tsx:167`); the waiting panel draws Us in `--team0` (`:6741`) |
| table panel accent | green `#4fb27a` (rgba 79,178,122) | `:6717-6720`, `:6767` | the green panel's edge, tag, open-seat dashes; no token |
| card face | `#fdfdf7` → `#f1f0e6` on `#f7f6ee` | `:2096` | opaque so cards never show through |
| suit ink | `--card-red` `#cf2f44`, `--card-black` `#23252e` | `:18-19` | |
| card back | blue `#33538b` → `#253d67`, crosshatch | `:2191` | |
| danger / error | `--danger` `#e05563`; error toast `#3a1e24` / ink `#ffd7dc` | `:20`, `:405` | |
| destructive label | `--destructive` `#f08a7e` | `:5641` | Leave, Delete in lists |
| low time | `#ff6b5b` | `:2028` | `.timer-ring.low` |
| table pills | `--pill-bg` rgba(8,20,14,.72) | `:2773` | HUD groups and seat pills on the felt |

**Companion art** has its own palettes, kept out of the UI system: `companion/palette.ts` (the
Tractor's colours) and `companion/storePalette.ts` (every other character). A new colourway is an entry
there. **Guide pages** render static HTML with their own constants (`guides/howto.ts:30-33` and the
`.hw-*` block below it), copied from these tokens.

**High contrast.** `prefers-contrast: more` lifts `--text-dim` and `--panel-edge` (`index.css:4721`);
`prefers-reduced-transparency` drops blurs (`:4707`); `forced-colors` draws system colours (`:2448`).

## 3. Typography

- **Stack:** `system-ui, -apple-system, "Segoe UI", sans-serif` (`index.css:34`); Chinese takes the
  script's PingFang face with tracking removed (`:7451-7463`); a code's monospace is
  `"SF Mono", Menlo, Consolas` (`:4458`).
- **Scale:** `--fs-10` … `--fs-20` (`:41-50`) follow the reader's text size up to 1.3×; in WebKit 1rem is
  the Dynamic Type body size (`:67-76`). Chrome text uses an `--fs-*` token (`a11yCss.test.ts` holds small
  labels to it). Card faces and table geometry stay in px so text size never moves a hand's hit map.
- **Roles in use:** body 16; buttons 14 semibold (`.btn`, `:168`); panel title `--fs-20` bold
  (`.tp-title`); status line `--fs-14`; kicker/tag `--fs-10`–`--fs-11` bold uppercase, tracked 0.1em;
  sheet title `--fs-17` semibold; large page title 34–40 bold, −0.4px (`.large-title`, `:6164`); the
  Play title 44 on a phone, 40 wide (`:5988`, `:5845`); card rank 0.24 × card width, weight 800 (`:2151`).
- **Weights:** 600 for controls, 700 for titles and labels, 800 for card indices and numbers.
- **Numbers:** every live number uses `font-variant-numeric: tabular-nums` (`polishCss.test.ts` lists them).

## 4. Components

- **Buttons** (`index.css:168-280`): actions 52 tall, switches 44, radius `--ctl-r` 14 (`:53-56`).
  A screen has one gold main action (`.btn.gold`); the second action is the raised neutral
  (`.btn.secondary`); a way out that undoes something is red-labelled (`.btn.danger`). Press is
  `scale(0.97)` (`:271`); disabled is 40% opacity. Bury fills gold from the left as cards are picked and
  stays full contrast (`:206-219`).
- **Table panel** (`.tp`, `:6717`, `queue/TablePanel.tsx`): one inline green card, Play's place while you
  are at a table: the title, the Us / Them seat columns, one status line, the primary button in a fixed
  place. Seats are 52-tall rows (`.tp-seat`); an open seat is a dashed green box with one "+". Its data
  is one table frame (`TABLE_FRAME.md`).
- **Cards** (`.card`, `:2090`): 5:7, radius 0.11 × width, cream face, small drop shadow. A selected card
  rises 18px with a gold ring (`:1786-1816`). Every hand card is drawn at full strength, legal or not. The coach's
  idle cue pulses the cards that follow the lead; a first game's preselected cards take the coach's gold
  ring with no pulse (`FLOWS.md`, the coach line).
- **HUD** (`Hud.tsx`, `.hud-bar` `:995`): game state only, Us / trump / Them levels and the points, then
  Chat and ⋯ (`FLOWS.md` "Decisions … afternoon").
- **Timer ring** (`.timer-ring`, `:1940`): gold on a 18% white track, red when low; its seconds sit
  clear of the stroke.
- **Confirm sheet** (`components/ConfirmSheet.tsx`, `.leave-sheet` `:6921`): a bottom sheet with a grab
  bar on a phone (`:6991`), a centred card at the table (`FLOWS.md` "One confirm sheet").
- **Sheet** (`.q-sheet`, `:6852`): bottom sheet on a phone, a centred dialog from 700px.
- **Menu** (`.hud-menu`, `:1181`): opaque `#0a0c11`, radius 12, so cards under it never read as rows.
- **Toast** (`.toast`, `:393`): top-centred; an error is red, a notice gold-outlined (`:7221`).
- **Tab bar** (`.tabbar`, `:5672`): a phone's floating glass pill, radius 32, max 480 wide.
- **Pills and chips**: radius 999px; a "Your table" pill is the way back to a table
  (`FLOWS.md` "Way back to your table").

## 5. Layout and spacing

- **Column caps:** the generic home column 680 (`.home-col`, `:6137`); the wide Play lobby 420
  (`.home-wide .play-tab > .lobby-panel`, `:5834-5836`); Me / Leaderboard / Collection 560 (`:6147`),
  sheets 520 (`:6859`, `:6995`), tab bar 480, side gutters `max(16px, safe-area)` (`:6132`).
- **Rhythm:** gaps of 4, 6, 8, 10, 12, 14 are the ones in use; `--ctl-gap` 8 between controls; a panel's
  inner padding 14. On the felt, `--space-xs/s/m/l` 4/8/12/16 (`:2777-2780`).
- **Felt geometry** is computed from the viewport and safe areas (`:2760-2860`): `--hand-cw`, `--trick-cw`,
  `--lift`. Read those before adding a fixed size to anything on the table.
- **A page is one layer** on its ground; real surfaces (the table panel, sheets, dialogs, grouped rows,
  stat tiles) keep theirs (`FLOWS.md` "Section 5").

## 6. Depth and elevation

Four levels, darkest shadow highest:

1. **Ground**: `--chrome` / `--page`, or the felt with an inset vignette.
2. **Surface**: panels and grouped rows, a 1px edge, no shadow.
3. **Lifted on the felt**: cards `0 2px 6px rgba(0,0,0,.35)` (`:2099`); a selected card adds the gold ring.
4. **Overlay**: toasts `0 8px 24px /.45`, menus `0 12px 30px /.5`, the `.panel` dialog `0 18px 50px /.45`,
   behind a scrim `rgba(6,10,8,.62)` with a 3px blur (`.modal-backdrop`, `:2201`).

Gold rings mark state (selected, focused, on turn), never depth.

## 7. Motion

- **Tokens:** `--dur-*` and `--ease-*` (`index.css:21-33`), mirrored by `DUR` and `EASE` in `motion.ts:10-29`
  and held equal by `motionTokens.test.ts`. `fast` 120 (press, fades), `resize` 180 (a card growing to
  new content), `reflow` 280, `flight` 340 (a card flying to the trick), `lift` / `sweep` 400, `count` 500,
  `pulse` 900. Easings: `out-expo` for flights and reflow, `back` for lifts and chip pops, `in-out` for the
  trick sweep.
- **Deal:** one card every 0.2 s, server-paced (`server/shengji/api/server.py:147`; offline
  `offline/server/server.ts:43`).
- **Helpers** (`motion.ts`) are visual only: they never delay or gate a state update, and do nothing under
  Reduce Motion or on the rotated portrait table.
- **Restraint:** the polish checklist in `FLOWS.md` governs motion (repeated actions get little, a static
  cue beside every motion, a reduce rule for every animation, nothing on first render, loops on
  `transform` / `opacity` only). `polishCss.test.ts`, `chromeCss.test.ts` and `nativeFeelCss.test.ts`
  enforce the mechanical parts.

## 8. Responsive behaviour

- **Phone first at every width:** each chrome component is built from its phone-portrait layout; wider
  screens centre and cap the column, with no side columns or desktop-only arrangements. The felt is the
  exception.
- **Home shell** (`home/route.ts:29`): below 700 wide (or 500 tall) a phone's bottom tab bar; from 700 × 501
  a top bar.
- **Table layouts** (`phoneLayout.ts:6-23`): `phone-landscape` for a short screen; `tablet-table` from
  810 × 740 or an upright touch screen from 744 × 900 (`FLOWS.md` "The iPad table: Fill").
- **Orientation:** the phone lobby is portrait and the table landscape; on the web a portrait phone draws
  the table turned a quarter turn (`.app.rotated`, `index.css:2734`) (`FLOWS.md` "Section 5").
- **Large desktop:** a mouse window from 1600 × 900 draws chrome ×1.25, from 2200 × 1200 ×1.4; touch
  screens never zoom.
- **Safe areas:** every edge uses `env(safe-area-inset-*)`, on the felt through `--safe-*` (`:2766-2769`).

## 9. Do's and don'ts

- Do reach for a token first; add one to `:root` when a role has none, then use it everywhere it applies.
- Do give a screen one gold main action, and keep gold for ranked, selection, focus and whose turn.
- Do keep every hand card at full strength; selection and preselection mark with gold rings, and only
  the coach's idle cue pulses.
- Do give a control a label only, and a panel at most one status line that changes the next move
  (`FLOWS.md` "Copy rule"; cut copy stays cut, `COPY_CUTS.md`).
- Do put a decision in the existing inline panel or the one confirm sheet; a new dialog, sheet or modal
  is a new surface and goes through `FLOWS.md` first (`flows.test.ts` lists them).
- Do build from the phone column and test at 375 × 667, sideways 667 × 375, iPad and 1440 × 900.
- Do use SVG icons in `currentColor`, one stroke weight per strip, emoji off controls.
- Do write secondary text on the felt in `--felt-text-dim`, never `--text` at reduced opacity.

## 10. Agent prompt guide

Before a UI change, state in the PR: the tokens used (or the one added), the component reused, the flow-map
row, and screenshots at phone portrait, the sideways table and desktop. Quick map:

| need | use |
|---|---|
| main action | `.btn.gold`, 52 tall, radius 14 |
| second action | `.btn.secondary` |
| leave / delete | red label (`--destructive` in lists, `.btn.danger` in panels) |
| text on chrome / felt | `--text`, `--text-dim` / `--felt-text-dim` |
| a duration | a `--dur-*` token or `DUR` |
| a confirmation | `ConfirmSheet` |
| a status at the table | the panel's one line or a toast |
| a team | `--team0` / `--team1`; words say Us / Them (`FLOWS.md` "Grammar") |

## Drift found

Candidates for a later tokens PR; nothing here is fixed yet.

- **Token values written as hex:** `#9aa3b2` (`--text-dim`) 14 times, `#10131a` (`--ctl-well`) 12,
  `#e9ecf2` (`--text`) 11, `#14171e` (`--chrome`) 8, `#333b49` (`--grp-edge`) 8, `#3a4250`
  (`--ctl-raised-edge`) 7, `#1b1f27` (`--page`) 5, `#f2c14e` (`--gold`) 5, e.g. `index.css:430`, `:799`,
  `:6747-6748`, `queue/playLines.css:102`, `watch/watch.css:37`.
- **Two names for one value:** `--grp` = `--ctl-raised` = `#242a35`; `--panel-edge` = `--ctl-well-edge` =
  `#2b323e`.
- **Near-duplicate greys:** secondary text as `#9aa3b2`, `#8a93a3` (`:4502`…`:4828`), `#8a929f` (`--muted`)
  and `#c4ccd8` / `#c3cad6`; white text as `#e9ecf2`, `#eef1f6` (`:6144`), `#e8ecf2` (guides).
- **Surfaces:** `--panel` `#1c2129` vs `--page` `#1b1f27`; bottom sheet `#232832` (`:7000`) vs `.q-sheet`
  `#1b1f27`; grab bars `#4a5262` vs `#4a5263`.
- **Reds:** `--danger` `#e05563`, `--destructive` `#f08a7e`, menu Leave `#f08a96` (`:1225`), `.btn.danger`
  ink `#f0a0aa`, low timer `#ff6b5b`; error toast ground `#3a1e24`.
- **Untokenised accents:** the table panel's green `#4fb27a` (8 uses); `--gold` fallback `#d9a441`
  (`:874`, `:2304`) differs from the token; guides use blue `#7fb2ff` for a team where the app uses
  `--team0` `#5b9dff`.
- **Radii:** `.btn` 10, `.btn.big` 12, controls `--ctl-r` 14; bottom sheets 22 (`.leave-sheet`) vs 14
  (`.q-sheet`); `.leave-sheet` card 18 vs `.panel` 16 vs `.hud-menu` 12. 39 distinct values in use.
- **Shadows:** eight different overlay shadows (`0 8px 24px`, `0 8px 28px`, `0 12px 30px`, `0 12px 40px`,
  `0 18px 50px`, `0 20px 50px`, at .45–.6); no elevation token.
- **Durations:** `--ease-out` is not in `EASE`; modals 0.25s, toasts 0.2s / 0.4s, sheets 320ms, the tab
  capsule 250ms and the tab swipe 280ms are literals beside the tokens.
- **Spacing:** `--space-*` exists only on the felt; chrome writes px gaps directly.
