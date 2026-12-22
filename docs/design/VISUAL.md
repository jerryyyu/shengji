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

Every colour, radius, shadow, spacing step and duration is a token in `web/src/tokens.css`, which
`index.css` imports first. Use the token; `tokensCss.test.ts` fails on a hex or `rgb()` literal anywhere
else under `web/src` (card art, companion art, Google's mark, two developer pages and the forced-colors
block aside). A translucent colour is its role's triplet with an alpha, `rgba(var(--gold-rgb), 0.25)`.

| role | token | value | use |
|---|---|---|---|
| strong text | `--text-strong` | `#ffffff` | titles, big numbers, ink on colour |
| text | `--text` | `#e9ecf2` | body text on chrome |
| second text | `--text-2` | `#c3cad6` | a panel's status line, Details |
| secondary text | `--text-dim` | `#9aa3b2` | on chrome; `--felt-text-dim` `#b8bfca` on the felt, where `--text-dim` fails AA |
| faint text | `--text-faint` | `#6c7585` | chevrons, separators, placeholders |
| ground | `--ground` | `#14171e` | body, `theme-color`, a table's page edge |
| page | `--page` | `#1b1f27` | Play, Leaderboard, Me, sheets, dialogs; `--page-lo` `#171b22` ends a panel's gradient |
| raised | `--raised` | `#242a35` | tapped controls, grouped rows, tiles |
| selected | `--raised-on` | `#2f3a4d` | the selected segment |
| well | `--well` | `#10131a` | typed in or switched |
| unavailable | `--off` / `--off-text` | `#1f242d` / `#7a8494` | an unavailable control |
| menu | `--menu` | `#0a0c11` | opaque menus over cards |
| edges | `--edge` / `--edge-raised` | `#2b323e` / `#3a4250` | wells, panels, menus / raised controls |
| danger | `--danger` | `#e05563` | error stroke, invalid field, badge |
| destructive words | `--danger-text` | `#f08a96` | Leave game, Delete account, Remove from my games, error lines |
| danger surfaces | `--danger-wash` `-face` `-edge` `-ink` | `#3a1e24` `#5a1f27` `#a23a48` `#ffd7dc` | error toast, confirm Leave face, its edge, ink on red |
| low time | `--felt-danger` | `#ff6b5b` | the low timer ring; `--danger` is 2.3:1 on the felt |
| gold | `--gold`, `--gold-soft` | `#f2c14e` | ranked, selection, focus, whose turn, the timer ring |
| gold action | `--gold-face-hi` / `-lo`, `--gold-ink` | `#8a6a22` → `#6b5219`, `#fff3cf` | `.btn.gold`; ink holds 4.5:1 |
| gold wash | `--gold-wash` / `-edge` | `#4a3a12` / `#9a6f12` | tag and warning grounds |
| teams | `--team0` / `--team1` | `#5b9dff` / `#ff9d4d` | Us / Them |
| table panel | `--table`, `--table-pill`, `--table-pill-edge` | `#4fb27a`, `#1f4a33`, `#2f7a52` | the green panel, presence dot, Your table pill |
| positive / negative | `--positive` / `--negative` | `#5cc488` / `#e07a5f` | switch on and rating up / rating down |
| felt | `--felt-1/2/3` | `#35845a` `#1d5638` `#123a26` | one radial gradient; `--felt-3` is the table's ground |
| cards | `--card-face*`, `--card-back-*`, `--card-red`, `--card-black` | | faces opaque under their gradient |

Component values with one owner (the X-ray panel's `--xr-*`, chat's `--chat-*`, seat tags, the
Leaderboard medals) are named in `tokens.css` beside the roles.

**Companion art** has its own palettes, kept out of the UI system: `companion/palette.ts` (the
Tractor's colours) and `companion/storePalette.ts` (every other character). A new colourway is an entry
there. **Guide pages** render static HTML; they read the values from `src/tokens.ts`, a mirror that
`tokensCss.test.ts` holds equal to `tokens.css`.

**High contrast.** `prefers-contrast: more` lifts `--text-dim` and `--edge` (`tokens.css`, last block);
`prefers-reduced-transparency` drops blurs; `forced-colors` draws system colours.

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

- **Buttons** (`site/chrome.css`, with the large title, grouped rows, leaderboard rows, stat tiles and the top bar's tabs): actions 52 tall, switches 44, radius `--ctl-r` 14 (`:53-56`).
  A screen has one gold main action (`.btn.gold`); the second action is the raised neutral
  (`.btn.secondary`); a way out that undoes something is red-labelled (`.btn.danger`). The main action
  sits on the right; leave, cancel and other exits sit on the left. Press is
  `scale(0.97)`; disabled is 40% opacity. Bury fills gold from the left as cards are picked and
  stays full contrast.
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
- **Rhythm:** a 2px grid, `--sp-2` … `--sp-32` in `tokens.css`; gaps of 4, 6, 8, 10, 12, 14 are the ones
  in use; `--ctl-gap` 8 between controls; a panel's inner padding 14. On the felt, `--space-xs/s/m/l`
  4/8/12/16.
- **Radius:** pick by what the element is: `--r-xs` 6 (marks inside a line: tags, badges), `--r-s` 10
  (small controls and rows inside a surface), `--r-m` 14 (every 44–52px control, inputs, grouped lists,
  menus, toasts, seats; `--ctl-r` is the same), `--r-l` 18 (surfaces that hold controls: panels, sheets,
  dialogs, tiles), `--r-pill` (chips, pills, the tab bar, switch tracks). Circles stay 50%; card corners
  stay 0.11 × card width.
- **Felt geometry** is computed from the viewport and safe areas (`:2760-2860`): `--hand-cw`, `--trick-cw`,
  `--lift`. Read those before adding a fixed size to anything on the table.
- **A page is one layer** on its ground; real surfaces (the table panel, sheets, dialogs, grouped rows,
  stat tiles) keep theirs (`FLOWS.md` "Section 5").
- **Site pages** (the guides, the rules and the bot ladder) share one frame (`site/site.css`, drawn by
  `site/pages.ts` for the static pages): the 升级 mark goes home, the tabs are Guides · Rules · Bot ladder
  in the top bar's glass pill (two rows on a phone, the top bar's shape from 700px), and Play is the page's
  one gold. The page ground is `--page`, the column 560 with `max(16px, safe-area)` gutters. From 1000px
  they use the desktop's width, capped at 1080: the ladder puts its standings beside a 340px rail, the guides
  hub sets three cards a row, and an article keeps a 720px line with its contents list in view beside it,
  the section being read marked in `--text-strong` with a short gold bar on the list's line. Titles are
  `.large-title` in white; lists are `.grp` rows (a title, at most one dim line, a chevron); gold appears
  only on links inside prose. The lit tab is the way up, so there are no visible breadcrumbs. The footer
  holds the site's pages, the policies, the language links and the bot note.

## 6. Depth and elevation

Four levels, darkest shadow highest:

1. **Ground**: `--ground` / `--page`, or the felt with an inset vignette.
2. **Surface**: panels and grouped rows, a 1px edge, no shadow.
3. **Lifted on the felt**: `--elev-1` (`0 2px 6px /.35`), cards and chips; a selected card adds the gold
   ring over `--shadow-lift`.
4. **Overlay**: `--elev-2` (`0 8px 24px /.45`) for menus, popovers, toasts and the tab bar; `--elev-3`
   (`0 18px 50px /.5`, `--elev-3-up` for a bottom sheet) for dialogs and sheets; behind a dialog the
   `--scrim` with a 3px blur.

`--knob` is part of a switch, not depth. Gold rings mark state (selected, focused, on turn), never depth.
`tokensCss.test.ts` holds every black drop shadow to a named token.

## 7. Motion

- **Tokens:** `--dur-*` and `--ease-*` (`tokens.css`), mirrored by `DUR` and `EASE` in `motion.ts`
  and held equal by `motionTokens.test.ts`. `stagger` 60 (per pair), `instant` 80 (a fade on press),
  `fast` 120 (press, hover colour), `resize` 180 (a card growing to new content), `enter` 200 (toast,
  popover and dialog fade-in, a sheet let go), `reflow` 280 (reflow, tab swipe, pull to refresh),
  `sheet` 320, `flight` 340 (a card flying to the trick), `lift` / `sweep` 400, `count` 500, `pulse` 900.
  Easings: `out` for most entrances, `in` for a sheet closing, `out-expo` for flights and reflow, `back`
  for lifts and chip pops, `in-out` for the trick sweep. Loops (a spinner, the deck pulse) keep their own
  period; `tokensCss.test.ts` holds every other UI duration to a token.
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
  exception, and so are the site pages (section 5), which are mostly read on a desktop.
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

**Motivated elements.** Every visual element helps the player orient, read state or act; one that only
shows it could be built is cut. The smells to look for (birep's "LLM UI Smells",
`gist.github.com/birep/bb865b2799d3f86d55fde62d7911afbb`): eyebrow labels (small monospace or tracked
capitals over a title); backend, model or prompt details in copy; pulsing badges or dots on a state that
is not changing; purple or aurora gradients; cards nested in cards; emoji as decoration; marketing copy on
a working screen; and a stock "tasteful" look (cream, editorial serif, terracotta) in place of this one.
`uiSmells.test.ts` holds three: emoji in UI source, internals in messages, and animation on a badge,
chip, pill, tag or dot that marks no live state, each against an exact list.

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

## Decisions

The drift list this file kept is closed by the token cleanup: one value per role, the literals in
`tokens.css`, and `tokensCss.test.ts` keeping it so. Merges under ΔE2000 2 drew the same screens,
measured per pixel by `web/scripts/token_shots.mjs`.

Values kept apart on purpose:

- `--felt-danger` stays its own red: `--danger` reads 2.3:1 on the felt, under the 3:1 a ring needs.
- Suit reds on dark (`--trump-red-ink`, `--xr-suit-red`) are named, not merged.
- Companion art, card faces and backs, and Google's mark keep their own colours.

The 13 visible changes approved on 12-06, one commit each so a reversal is one revert:

| # | change | from → to |
|---|---|---|
| 1 | One red for destructive words | `#f08a7e`, `#f0a0aa`, `#ff6b6b`, `#ff8a97` → `--danger-text` `#f08a96` |
| 2 | Danger grounds share the Leave face | red button edge `#5a2b33` → `--danger-face`; Leave ink `#ffd0d6` → `--danger-ink`; chat badge `#d9534f` → `--danger` |
| 3 | One secondary grey | `--muted` `#8a929f`, `#8a93a3`, `#aab2bf`, `#aab3c2`, `#8c96a6` → `--text-dim` `#9aa3b2` |
| 4 | One raised edge | `--grp-edge` `#333b49` → `--edge-raised` `#3a4250` |
| 5 | Sheets on one ground | phone sheet `#232832` → `--page`; button hover `#313a48` → `--raised-on` |
| 6 | Sheet corners 18 | phone confirm sheet 22, queue sheet 14 → `--r-l` |
| 7 | Every button 14 | `.btn` 10 → `--r-m` |
| 8 | Disabled Start looks like disabled Play | `#2a2f38` / grey → `--off` / `--off-text`, `--edge` |
| 9 | One switch green | Wait for people's `#34c759` → `--positive` |
| 10 | One gold wash for tags | host, away tags and the warning pill → `--gold-wash` |
| 11 | Guides use the app's blue and label grey | How to play's `#7fb2ff` → `--team0`, `#d3d8e0` → `--text-2` |
| 12 | Dialogs fade in 200 ms | 250 ms fades → `--dur-enter`; tab capsule 250 → `--dur-reflow` 280 |
| 13 | Three overlay shadows | menus, popovers, tab and top bars → `--elev-2`; dialogs, sheets, X-ray → `--elev-3` |

With them went the snap of radii and small shadows within 2px of a step, and `--panel` into `--page`:
merges the proposal counted as invisible that the per-pixel pass showed at corners and edges.
