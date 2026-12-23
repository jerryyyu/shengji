# Lifecycle checklist

Reviews of server, room and Nearby changes keep finding bugs in these transitions.
A change that touches one names it in the PR and drives it in a test through the
listed helper (bare file names are in `server/tests/`); steady state is not enough.

## 1. Cancel mid-search or mid-deal

A task cancelled at an await (bot search, ratings read, queue search) commits
nothing, sends no later frame and drains its worker.

- `test_bot_scheduler.py`: `_blocking_deal_room` and `_patch_deal`, as in
  `test_cancelling_the_deal_during_a_bot_search_stops_it` (#1776).
- `test_matchmaking.py`: the `wsenv` fixture and its `Clock`, as in
  `test_ws_a_guest_who_signs_in_while_searching_alone_leaves_the_queue`.
- `test_ladder_table.py`: `VirtualClock` and `drive`, as in
  `test_a_cancel_while_a_house_bot_thinks_commits_nothing` and
  `test_a_cancel_while_awaiting_a_remote_seat_commits_nothing`.
- `test_ladder_routes.py`: `Env` and `answer_until`, as in
  `test_a_shutdown_answers_an_open_long_poll_and_commits_nothing`.
- `test_ladder_house.py`: a shutdown while a model house bot thinks in its
  worker process kills the worker and autoplays nothing,
  `test_shutdown_kills_the_worker_and_leaves_the_game_resumable`.

## 2. Round replaced during an await

After any `await` the round, seat holders or level may have changed. Re-check
them under `room.lock` before committing; on a mismatch, discard or redo.

- `test_bot_scheduler.py`: `test_a_replaced_round_sees_nothing_of_the_old_deal`
  and `_paced_deal` (a virtual clock over the real `run_deal`) (#1776).
- `test_ranked_bots.py`:
  `test_a_handover_between_search_and_commit_replays_the_turn_at_advanced` and
  `test_a_seat_that_changes_during_the_settling_read_is_read_again` (#1781);
  for a later round's level rise, `test_a_round_replaced_during_the_rise_read_changes_nothing`
  and `test_a_seat_that_changes_during_the_rise_read_is_read_again`.

## 3. Seat or identity change mid-game

A handover from the open table or queue, a mid-round claim, or a resume as a
different account changes who holds a seat. Every per-seat decision cached at
round or game start is checked against the new holder.

- `test_ratings.py`: `Table` (four assigned seats played in-process), as in
  `test_a_mid_round_claimant_does_not_change_the_round_for_the_others`.
- `test_ranked_bots.py`: `test_a_guest_seat_resumed_as_a_1200_account_promotes`
  and `test_a_guest_who_signs_in_during_the_opening_deal_is_read_as_the_account` (#1781);
  a seat's ring follows its holder, and a newcomer waiting for a seat is sent rings as
  themselves: `test_rings.py`,
  `test_a_newcomer_waiting_for_a_seat_sees_rings_as_themselves_not_as_the_player_who_left`;
  a holder check overlapping a later round's rise read, in both completion orders:
  `test_the_rise_settle_is_authoritative_over_an_overlapping_seat_check`.

## 4. Old and new peers

A Nearby host and joiner, or the app and the server, can run different builds.
A new field is optional both ways, an older peer ignores it, and the new peer
still behaves correctly without it.

- `web/src/nearbyRestart.test.ts`: `phone(t, { oldHost: true })`, as in the
  "an older host" cases (#1769).
- `test_rings.py`: `test_with_the_switch_off_or_not_covering_the_viewer_no_byte_changes`; in the
  app, `web/src/boards/Rings.test.tsx`, a seat with a field this build has never heard of.
- `web/src/offline/server/nearby/nearby.test.ts`: a joiner of an older build, which sends no ring, and a newer one's
  unknown board, in "the ring of each player's board".

## 5. Crash or retry before confirmation

A once-only step (storage or cookie move, schema migration, marker write) is
marked done only once confirmed: a kill, timeout or offline launch before then
offers it again, and a repeat after an unconfirmed success writes nothing new.

- `test_device_accounts.py`: `test_a_fresh_database_matches_a_migrated_one`.
- `test_ladder_store.py`: `test_a_fresh_database_matches_a_migrated_one`; a ladder
  match resumed from its action log, including a write that landed just before the
  kill: `test_ladder_table_resume.py`,
  `test_a_kill_after_the_write_and_before_the_apply_resumes_from_the_log`; the
  server's own startup resuming it and its queue: `test_ladder_routes.py`,
  `test_a_game_running_at_shutdown_resumes_at_startup`.
- `test_ladder_house.py`: a model worker killed mid-game leaves its house seats
  autoplayed with no strike and a new worker answers after the backoff,
  `test_a_killed_worker_autoplays_the_seat_without_a_strike_and_restarts`.
- #1790 (the iOS origin move): a pure `OriginMoveLedger` driven through interrupted
  launches in `web/ios/App/AppChecks/OriginMove/main.swift`, on that PR's branch.

## 6. Frame ordering and client-visible state

Each change a client can see gets its own frame, in commit order; coalescing
two changes into one later frame hides the first from the seated players.

- `test_bot_scheduler.py`: `_seated_deal` and `_declarations_shown`, as in
  `test_a_bot_declaration_reaches_the_seated_player_before_the_next_card` and
  `test_a_human_declaration_during_a_bot_search_is_ordered_first` (#1776).
- `test_ranked_bots.py`: `_frames`, as in
  `test_no_frame_differs_between_a_beginner_a_standard_and_an_advanced_ranked_table` (#1781).

## 7. Reconnect with a stale or kept token

A reconnect may carry a token for a seat another link, phone or account now
holds, or none after a lost Leave. One person never gets two seats, and a stale
link never detaches a newer one.

- `test_server_ws.py`: `test_stale_socket_cannot_detach_a_newer_connection` and
  `test_claiming_a_seat_rotates_its_token`.
- `web/src/offline/server/nearby/oneSeat.test.ts`: `seatedAt3`;
  `web/src/nearbyRestart.test.ts`: `forgetKeptSeat` (#1769).
- `web/src/nearbyChaosPage.test.ts`: the seed-30050 replays (#1770), `KeptToken`.
- A watcher's kept token (`test_spectate.py`): a leave or read from an older
  Watch session changes nothing
  (`test_a_leave_from_an_older_session_changes_nothing`), a follow numbered
  below the Next that moved the token counts nowhere
  (`test_a_follow_numbered_below_the_next_that_moved_the_token_counts_nowhere`), a
  follow after a Next whose answer was lost takes the token back
  (`test_a_follow_after_a_next_whose_answer_was_lost_takes_the_token_back`), one token
  counts at one table, and a rate-limited reopen with a late first answer
  counts nothing (`test_a_late_answer_after_leave_and_a_rate_limited_reopen_count_nothing`;
  in the browser, `e2e/watch.mjs` `watch-count-*`); a read finishing after a
  newer reopen leaves the newer watch, failing or not
  (`test_an_older_read_finishing_after_a_newer_reopen_leaves_the_newer_watch`,
  two overlapping handlers); a pick overtaken by later Nexts counts nowhere,
  in every order its reads settle in
  (`test_picks_overtaken_by_later_nexts_count_nowhere_whatever_order_they_settle_in`;
  `e2e/watch.mjs` `watch-next-overtaken`) (#2023).
- A ladder bot's key and long-poll (`test_ladder_routes.py`): a rotated key
  keeps the seat and the old key loses it at once
  (`test_a_rotated_key_keeps_the_seat_and_the_old_key_loses_it_mid_game`), and a
  newer long-poll answers the older one
  (`test_a_long_poll_wakes_on_the_next_card_and_times_out_on_its_wait`).
