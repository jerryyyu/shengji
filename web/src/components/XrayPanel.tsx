// Hidden debug overlay: "what would the bot do in my position".
//
// Activation (deliberately hidden, no visible UI for normal users): set the
// debug token manually in the devtools console —
//     localStorage.setItem("shengji.debug", "<SHENGJI_DEBUG_TOKEN>")
// then press "x" on the Table screen to toggle this panel. The server only
// mounts /debug/xray when started with SHENGJI_DEBUG_XRAY=1 and a
// SHENGJI_DEBUG_TOKEN, which the panel sends in the X-Debug-Token header.

import { useEffect, useState } from "react";
import type { GameState } from "../protocol";
import { SUIT_SYMBOL, isRedCode, shortLabel } from "./Card";

interface XrayCandidate {
  play: string[];
  // Play analysis was added after the original xray endpoint. Keep all of
  // these optional so a browser can still inspect an older server.
  attackers_avg?: number | null;
  se?: number | null;
  paired_se_vs_incumbent?: number | null;
  selection_worlds?: number | null;
  model_score?: number | null;
  old_ballot?: boolean | null;
  incumbent?: boolean | null;
  model_nominated?: boolean | null;
  heuristic_pick?: boolean;
  report_finalist?: boolean;
  bot_plays?: boolean;
  // The pv-search record: the value head's level per admitted candidate, its
  // policy log-odds, and which row the selection and the played cards are.
  acting_team_levels?: number | null;
  policy_log_odds?: number | null;
  anchor?: boolean;
  selected?: boolean;
  forced_component?: boolean;
  // release 49+: the value rank, the lead confirmation's challenger and its
  // paired delta, the singleton challenger's admission, the exact stages' values
  rank?: number | null;
  lead_confirm_challenger?: boolean;
  lead_confirm_delta?: number | null;
  lead_confirm_se?: number | null;
  singleton_added?: boolean;
  search_value?: number | null;
  exact_score?: number | null;
}

type Scalar = number | string | boolean | null;

// The verdict blocks every decision view carries (server `debug_play._pv_verdict`,
// `debug._bury_verdict`, `debug._declare_verdict`). All optional: an older
// server, or a record from an older release, leaves them out and the panel
// shows n/a.
interface XrayWarning {
  code: string;
  severity: "degraded" | "info" | string;
  text: string;
}

interface XrayModelIds {
  value?: string | null;
  prior?: string | null;
  belief?: string | null;
}

interface XrayPipelineStage {
  stage: string;
  status: string;
  changed: boolean;
  play: string | null;
  detail: string;
}

interface XrayTopRow {
  play: string[] | string;
  value: number | null;
  prior_log_odds?: number | null;
  margin_to_next: number | null;
  anchor?: boolean;
  heuristic?: boolean;
  bot_plays?: boolean;
}

interface XrayVerdict {
  summary?: string;
  decided_by?: string;
  played?: string[];
  chosen_value?: number | null;
  margin_to_next?: number | null;
  top?: XrayTopRow[];
  pipeline?: XrayPipelineStage[];
  warnings?: XrayWarning[];
  degraded?: boolean;
  model_ids?: XrayModelIds | null;
  gap?: number | null;
  threshold?: number | null;
}

interface XrayAnalysis {
  source?: string;
  historical_decision?: boolean;
  schema?: string;
  policy?: string;
  reason?: string;
  applied_rules?: string[];
  anchor_selected?: boolean | null;
  selected_index?: number | null;
  work_complete?: boolean | null;
  sampling?: Record<string, number | null> | null;
  admission?: Record<string, Scalar> | null;
  stages?: Record<string, Record<string, Scalar | Scalar[]>> | null;
  fallback?: {
    source?: "heuristic" | "policy";
    error_class?: string;
    error_stage?: string;
    budget_seconds?: number | null;
  } | null;
  snapshot?: {
    trick_number?: number | null;
    plays_in_trick?: number | null;
    acting_seat?: number | null;
  } | null;
  model?: {
    backend?: string | null;
    checkpoint_sha256?: string | null;
    source_checkpoint_sha256?: string | null;
    encoding?: string | null;
    effective_encoding?: string | null;
    max_batch?: number | null;
    device?: string | null;
    encoder_version?: number | null;
  } | null;
  model_score_units?: string;
  selection_score_units?: string;
  report_gap_units?: string;
  report?: {
    gap?: number | null;
    se?: number | null;
    worlds?: number | null;
    critical?: number | null;
    statistic?: number | null;
    min_gain?: number | null;
    rule?: string;
    complete?: boolean | null;
  } | null;
  recipe?: {
    worlds?: number | null;
    alternatives?: number | null;
    selection_worlds?: number | null;
    batch_size?: number | null;
    report_worlds_requested?: number | null;
    report_min_gain?: number | null;
    cap?: number | null;
    serving_budget_seconds?: number | null;
    encoder_version?: number | null;
  } | null;
  shortlist?: {
    legal_count?: number | null;
    production_count?: number | null;
    wall_seconds?: number | null;
    retained_count?: number | null;
    offballot_played?: boolean;
  } | null;
  work?: {
    selection_rollouts?: number | null;
    report_rollouts?: number | null;
    total_rollouts?: number | null;
    value_evaluations?: number | null;
    value_batches?: number | null;
    worlds?: number | null;
  } | null;
  search_seconds?: number | null;
  evaluation_seconds?: number | null;
  candidate_count?: number | null;
  candidates_truncated?: boolean;
  model_ids?: XrayModelIds | null;
  draws?: Record<string, Record<string, number | null>> | null;
  verdict?: XrayVerdict | null;
}

interface XrayDeclareRecord {
  schema?: string;
  gate?: string;
  evaluated?: boolean;
  heuristic?: string;
  value_choice?: string | null;
  played?: string;
  changed?: boolean;
  worlds?: number | null;
  worlds_completed?: number | null;
  fallback_reason?: string | null;
  outcomes?: string;
  outcome_means?: (number | null)[] | null;
  heuristic_mean?: number | null;
  best_mean?: number | null;
  margin?: number | null;
  seconds?: number | null;
  // the model-free first-round variant
  chosen?: string;
  strength?: number | null;
  options?: number | null;
}

interface XrayDeclare {
  policy: string;
  phase: string;
  final: boolean;
  cards_dealt: number;
  options: string[][];
  chosen: string[] | null;
  current: { seat: number; cards: string[]; strength: number } | null;
  record: XrayDeclareRecord | null;
  evaluation_seconds: number;
  model_ids?: XrayModelIds | null;
  verdict?: XrayVerdict | null;
}

interface XrayBuryCandidate {
  cards: string[];
  sources: string[];
  banker_avg: number | null;
  worlds: number;
  incumbent: boolean;
  raw_winner: boolean;
  bot_buries: boolean;
  // the wide value-only chooser: the banker team's expected signed level
  value?: number | null;
  rank?: number | null;
  margin_to_next?: number | null;
}

interface XrayBuryWork {
  cap?: number;
  worlds_requested?: number;
  worlds_used?: number;
  attempts?: number;
  attempt_cap?: number;
  candidate_rollouts?: number;
  complete?: boolean;
}

interface XrayBuryAnalysis {
  policy: string;
  mode: string;
  chosen: string[];
  reason: string;
  fallback: boolean;
  margin: number | null;
  gap_vs_incumbent: number | null;
  search_secs: number;
  work: XrayBuryWork | null;
  sampler_delta: Record<string, number> | null;
  candidates: XrayBuryCandidate[];
  chooser?: string;
  candidate_count?: number;
  candidates_truncated?: boolean;
  value_units?: string;
  model_positions?: number | null;
  belief?: {
    bury_belief_worlds?: boolean | null;
    bury_belief_fallbacks?: number | null;
    bury_belief_error?: string | null;
    bury_belief_ms?: number | null;
  } | null;
  model_ids?: XrayModelIds | null;
  verdict?: XrayVerdict | null;
}

interface XrayData {
  seat: number;
  phase?: string;
  hand: string[];
  is_attacker: boolean | null;
  voids: Record<string, string[]>;
  unseen_trumps: number | null;
  unseen_by_suit: Record<string, string[]>;
  boss_cards: string[];
  ruff_risky_suits: string[];
  candidates: XrayCandidate[] | null;
  bury: XrayBuryAnalysis | null;
  analysis?: XrayAnalysis | null;
  // before trump exists the overlay is the declaration decision alone
  declare?: XrayDeclare | null;
}

function scalarText(value: Scalar | Scalar[] | undefined): string {
  if (Array.isArray(value)) return value.map((v) => scalarText(v)).join(", ");
  if (value === null || value === undefined) return "unavailable";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(3);
  return String(value);
}

/** One optional rule's record block: its fields with the rule prefix dropped. */
function StageBlock({ name, block }: { name: string; block: Record<string, Scalar | Scalar[]> }) {
  const prefix = `${name}_`;
  return (
    <div className="xr-dim">
      <span className="xr-label">{name}</span>
      {Object.entries(block).map(([key, value]) => (
        <span key={key}>
          {" · "}
          {key.startsWith(prefix) ? key.slice(prefix.length) : key} {scalarText(value)}
        </span>
      ))}
    </div>
  );
}

function signed(value: number | null | undefined, digits = 3): string {
  return typeof value === "number" && Number.isFinite(value)
    ? `${value >= 0 ? "+" : ""}${value.toFixed(digits)}`
    : "n/a";
}

function playText(play: string[] | string | null | undefined): string {
  if (play === null || play === undefined) return "";
  return Array.isArray(play) ? play.join(" ") : play;
}

function PlayCodes({ play }: { play: string[] | string | null | undefined }) {
  const codes = playText(play).split(" ").filter((c) => c.length > 0);
  if (codes.length === 0) return <span className="xr-dim">—</span>;
  return (
    <span className="xr-cards">
      {codes.map((c, i) => (c === "PASS" ? <span key={i}>PASS</span> : <CodeSpan key={i} c={c} />))}
    </span>
  );
}

/** The packages that decided: value / prior / belief sha256 prefixes. */
function ModelIds({ ids }: { ids: XrayModelIds | null | undefined }) {
  return (
    <div className="xr-row xr-ids">
      <span className="xr-label">packages</span>
      {ids === null || ids === undefined ? (
        <span className="xr-dim">n/a (the record names no package ids)</span>
      ) : (
        <span>
          value {ids.value ?? "n/a"} · prior {ids.prior ?? "n/a"} · belief {ids.belief ?? "n/a"}
        </span>
      )}
    </div>
  );
}

/** One badge: a count of degradations, or OK; info notes never raise it. */
function HealthBadge({ verdict }: { verdict: XrayVerdict | null | undefined }) {
  if (verdict === null || verdict === undefined || verdict.warnings === undefined) {
    return <span className="xr-badge na">health n/a</span>;
  }
  const degraded = verdict.warnings.filter((w) => w.severity === "degraded");
  return degraded.length > 0 ? (
    <span className="xr-badge warn" title={degraded.map((w) => w.text).join("\n")}>
      ⚠ degraded ({degraded.length})
    </span>
  ) : (
    <span className="xr-badge ok">OK</span>
  );
}

/** The at-a-glance block: what was decided, by which stage, the top
 *  alternatives with their margins, the stage pipeline, warnings and packages. */
function VerdictCard({ verdict, valueLabel }: { verdict: XrayVerdict | null | undefined; valueLabel: string }) {
  if (verdict === null || verdict === undefined) {
    return (
      <div className="xr-verdict">
        <div className="xr-row">
          <HealthBadge verdict={verdict} />
          <span className="xr-dim">verdict n/a (an older server)</span>
        </div>
      </div>
    );
  }
  return (
    <div className="xr-verdict">
      <div className="xr-row">
        <HealthBadge verdict={verdict} />
        {verdict.decided_by !== undefined ? <span className="xr-tag decided">decided by {verdict.decided_by}</span> : null}
      </div>
      <div className="xr-summary">{verdict.summary ?? "n/a"}</div>
      {verdict.warnings && verdict.warnings.length > 0 ? (
        <ul className="xr-warnings">
          {verdict.warnings.map((w, i) => (
            <li key={i} className={w.severity === "degraded" ? "warn" : "info"}>
              {w.severity === "degraded" ? "⚠ " : "ⓘ "}
              {w.text}
            </li>
          ))}
        </ul>
      ) : null}
      {verdict.top && verdict.top.length > 0 ? (
        <div className="xr-top">
          <div className="xr-top-row xr-top-head">
            <span>top by {valueLabel}</span>
            <span className="xr-num">value</span>
            <span className="xr-num">prior</span>
            <span className="xr-num">to next</span>
          </div>
          {verdict.top.map((row, i) => (
            <div key={i} className={`xr-top-row${row.bot_plays ? " bot" : ""}`}>
              <span>
                <PlayCodes play={row.play} />
                {row.bot_plays ? <span className="xr-tag bot">chosen</span> : null}
                {row.anchor ? <Flag>anchor</Flag> : null}
                {row.heuristic ? <Flag>heuristic</Flag> : null}
              </span>
              <span className="xr-num">{signed(row.value)}</span>
              <span className="xr-num">{row.prior_log_odds === undefined ? "" : metric(row.prior_log_odds, 2)}</span>
              <span className="xr-num">{signed(row.margin_to_next)}</span>
            </div>
          ))}
        </div>
      ) : null}
      {verdict.pipeline && verdict.pipeline.length > 0 ? (
        <ol className="xr-pipeline">
          {verdict.pipeline.map((stage, i) => (
            <li key={i} className={stage.changed ? "changed" : ""}>
              <span className="xr-stage">{stage.stage}</span>
              <span className="xr-tag">{stage.status}</span>
              {stage.changed ? <span className="xr-tag changed">changed the play</span> : null}
              {stage.play ? <PlayCodes play={stage.play} /> : null}
              {stage.detail ? <div className="xr-dim">{stage.detail}</div> : null}
            </li>
          ))}
        </ol>
      ) : null}
      <ModelIds ids={verdict.model_ids} />
    </div>
  );
}

type XrayResp = XrayData | { error: string };

function isError(r: XrayResp): r is { error: string } {
  return "error" in r;
}

/** Card code rendered with a suit symbol, colored like the rest of the app. */
function CodeSpan({ c, boss }: { c: string; boss?: boolean }) {
  return (
    <span className={`xr-code ${isRedCode(c) ? "red" : "black"}${boss ? " boss" : ""}`}>
      {shortLabel(c)}
    </span>
  );
}

function SuitSpan({ s }: { s: string }) {
  if (s === "T") return <span className="xr-suit trump">T</span>;
  const red = s === "H" || s === "D";
  return <span className={`xr-suit ${red ? "red" : "black"}`}>{SUIT_SYMBOL[s] ?? s}</span>;
}

function metric(value: number | null | undefined, digits = 1): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(digits)
    : "unavailable";
}

function integerMetric(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? String(value)
    : "unavailable";
}

function seconds(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? `${value.toFixed(3)}s`
    : "unavailable";
}

function Flag({ children }: { children: string }) {
  return <span className="xr-tag">{children}</span>;
}

export default function XrayPanel({ state, onClose }: { state: GameState; onClose: () => void }) {
  const [data, setData] = useState<XrayResp | null>(null);
  const room = state.room;
  const seat = state.you;

  // Fetch fresh on every open (the panel unmounts when toggled closed).
  useEffect(() => {
    let cancelled = false;
    const token = localStorage.getItem("shengji.debug") ?? "";
    // Same origin as the WS: the vite dev server proxies nothing, so target
    // the backend port directly in dev.
    const base = import.meta.env.DEV ? `http://${location.hostname}:8000` : "";
    const url = `${base}/debug/xray?room=${encodeURIComponent(room)}&seat=${seat}`;
    fetch(url, { headers: { "X-Debug-Token": token } })
      .then((r) => r.json() as Promise<XrayResp>)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch((e: unknown) => {
        if (!cancelled) setData({ error: String(e) });
      });
    return () => {
      cancelled = true;
    };
  }, [room, seat]);

  const nameOf = (s: number) => state.players.find((p) => p.seat === s)?.name ?? `Seat ${s}`;

  let body;
  if (data === null) {
    body = <div className="xr-dim">loading…</div>;
  } else if (isError(data)) {
    body = <div className="xr-error">{data.error}</div>;
  } else {
    const boss = new Set(data.boss_cards);
    const declaring = data.declare !== null && data.declare !== undefined;
    const pv = (data.analysis?.schema ?? "").startsWith("pv-search");
    const fallbackLabel = data.analysis?.fallback?.source === "policy" ? "policy head" : "heuristic";
    body = (
      <>
        <div className="xr-section">
          <div className="xr-head">
            hand ({data.hand.length})
            {data.is_attacker !== null ? (
              <span className="xr-dim"> — {data.is_attacker ? "attacker" : "defender"}</span>
            ) : null}
          </div>
          <div className="xr-cards">
            {data.hand.map((c, i) => (
              <CodeSpan key={i} c={c} boss={boss.has(c)} />
            ))}
          </div>
        </div>

        {declaring ? (
          <div className="xr-section">
            <div className="xr-head">
              declaration — {data.declare!.policy}
              <span className="xr-dim">
                {" "}· {data.declare!.final ? "grace window" : "during the deal"} · {data.declare!.cards_dealt} cards dealt
              </span>
            </div>
            <VerdictCard verdict={data.declare!.verdict} valueLabel="expected signed levels (this seat's team)" />
            <div className="xr-row">
              <span className="xr-label">bot declares</span>
              <span className="xr-cards">
                {data.declare!.chosen === null ? (
                  // Mid-deal, a null means no declaration at this chance; the bot
                  // can still declare on a later card. Only the grace window is a pass.
                  <span className="xr-dim">{data.declare!.final ? "pass" : "no declaration at this chance"}</span>
                ) : (
                  data.declare!.chosen.map((c, i) => <CodeSpan key={i} c={c} />)
                )}
              </span>
              {data.declare!.record?.changed === true ? <Flag>value changed it</Flag> : null}
            </div>
            <div className="xr-row">
              <span className="xr-label">options</span>
              <span className="xr-cards">
                {data.declare!.options.length > 0 ? (
                  data.declare!.options.map((option, i) => (
                    <span key={i} className="xr-cards">
                      {option.map((c, j) => <CodeSpan key={j} c={c} />)}
                      {i < data.declare!.options.length - 1 ? <span className="xr-dim"> / </span> : null}
                    </span>
                  ))
                ) : (
                  <span className="xr-dim">none</span>
                )}
              </span>
            </div>
            <div className="xr-row">
              <span className="xr-label">on the table</span>
              {data.declare!.current === null ? (
                <span className="xr-dim">no declaration yet</span>
              ) : (
                <span className="xr-cards">
                  {nameOf(data.declare!.current.seat)}:{" "}
                  {data.declare!.current.cards.map((c, i) => <CodeSpan key={i} c={c} />)}
                  <span className="xr-dim"> strength {data.declare!.current.strength}</span>
                </span>
              )}
            </div>
            {data.declare!.record === null ? (
              <div className="xr-dim">heuristic declaration · no value evaluation on this chance</div>
            ) : (
              <>
                <div className="xr-dim">
                  {data.declare!.record.schema ?? "record"}
                  {" · "}gate {data.declare!.record.gate ?? "unavailable"}
                  {" · "}evaluated {String(data.declare!.record.evaluated ?? "unavailable")}
                  {data.declare!.record.fallback_reason ? ` · fallback ${data.declare!.record.fallback_reason}` : ""}
                  {" · "}worlds {integerMetric(data.declare!.record.worlds_completed)}/{integerMetric(data.declare!.record.worlds)}
                  {" · "}{seconds(data.declare!.record.seconds)}
                </div>
                <div className="xr-dim">
                  heuristic {data.declare!.record.heuristic ?? "unavailable"}
                  {" · "}value choice {data.declare!.record.value_choice ?? "unavailable"}
                  {" · "}played {data.declare!.record.played ?? "unavailable"}
                  {" · "}margin {metric(data.declare!.record.margin, 3)}
                </div>
                {data.declare!.record.outcomes !== undefined ? (
                  <div className="xr-dim">
                    outcomes {data.declare!.record.outcomes}
                    {" · "}means {scalarText(data.declare!.record.outcome_means ?? null)} (expected signed levels, this seat's team)
                  </div>
                ) : null}
              </>
            )}
          </div>
        ) : null}

        {declaring ? null : (
        <>
        <div className="xr-section">
          <div className="xr-head">boss cards</div>
          <div className="xr-cards">
            {data.boss_cards.length > 0 ? (
              data.boss_cards.map((c, i) => <CodeSpan key={i} c={c} boss />)
            ) : (
              <span className="xr-dim">none</span>
            )}
          </div>
        </div>

        <div className="xr-section">
          <div className="xr-head">voids</div>
          {Object.entries(data.voids).map(([s, suits]) => (
            <div key={s} className="xr-row">
              <span className="xr-label">{nameOf(Number(s))}</span>
              {suits.length > 0 ? (
                suits.map((su, i) => <SuitSpan key={i} s={su} />)
              ) : (
                <span className="xr-dim">—</span>
              )}
            </div>
          ))}
        </div>

        <div className="xr-section">
          <div className="xr-head">
            unseen <span className="xr-dim">(trumps: {data.unseen_trumps})</span>
          </div>
          {Object.entries(data.unseen_by_suit).map(([s, codes]) => (
            <div key={s} className="xr-row">
              <SuitSpan s={s} />
              <span className="xr-cards">
                {codes.length > 0 ? (
                  codes.map((c, i) => <CodeSpan key={i} c={c} boss={boss.has(c)} />)
                ) : (
                  <span className="xr-dim">—</span>
                )}
              </span>
            </div>
          ))}
        </div>

        <div className="xr-section">
          <div className="xr-head">ruff-risky suits</div>
          <div className="xr-cards">
            {data.ruff_risky_suits.length > 0 ? (
              data.ruff_risky_suits.map((s, i) => <SuitSpan key={i} s={s} />)
            ) : (
              <span className="xr-dim">none</span>
            )}
          </div>
        </div>
        </>
        )}

        {data.analysis !== null && data.analysis !== undefined && pv ? (
          <div className="xr-section">
            <div className="xr-head">play analysis</div>
            <VerdictCard verdict={data.analysis.verdict} valueLabel="value (expected signed levels, acting team)" />
            <details className="xr-raw">
            <summary>raw detail</summary>
            <div className="xr-dim">isolated current-state replay · not historical decision</div>
            {data.analysis.snapshot !== null && data.analysis.snapshot !== undefined ? (
              <div className="xr-dim">
                state trick {integerMetric(data.analysis.snapshot.trick_number)}
                {" · "}plays {integerMetric(data.analysis.snapshot.plays_in_trick)}
                {" · "}acting seat {integerMetric(data.analysis.snapshot.acting_seat)}
              </div>
            ) : null}
            <div className="xr-row">
              <span className="xr-label">policy</span>
              <span style={{ overflowWrap: "anywhere" }}>{data.analysis.policy ?? "unavailable"}</span>
            </div>
            <div className="xr-row">
              <span className="xr-label">model backend</span>
              <span>{data.analysis.model?.backend ?? "unavailable"}</span>
            </div>
            <div className="xr-row">
              <span className="xr-label">package checkpoint</span>
              <span style={{ overflowWrap: "anywhere" }}>
                {data.analysis.model?.checkpoint_sha256 ?? "unavailable"}
              </span>
            </div>
            <div className="xr-row">
              <span className="xr-label">source checkpoint</span>
              <span style={{ overflowWrap: "anywhere" }}>
                {data.analysis.model?.source_checkpoint_sha256 ?? "unavailable"}
              </span>
            </div>
            <div className="xr-dim">
              recipe W={integerMetric(data.analysis.recipe?.worlds)}
              {" · "}K={integerMetric(data.analysis.recipe?.alternatives)}
              {" · "}cap={integerMetric(data.analysis.recipe?.cap)}
              {" · "}budget {seconds(data.analysis.recipe?.serving_budget_seconds)}
              {" · "}encoder v{integerMetric(data.analysis.recipe?.encoder_version)}
            </div>
            <div className="xr-dim">
              W sampled worlds · K admitted candidates (the anchor first) · value is the head's expected signed level for the acting team
            </div>
            <div className="xr-row">
              <span className="xr-label">decision</span>
              <span>
                {data.analysis.reason ?? "unavailable"}
                {data.analysis.schema === "pv-search-fallback-v1"
                  ? ` · fallback to the ${fallbackLabel} (${data.analysis.fallback?.error_class || "unavailable"}${data.analysis.fallback?.error_stage ? ` at ${data.analysis.fallback.error_stage}` : ""})`
                  : data.analysis.anchor_selected === true
                    ? " · anchor kept"
                    : data.analysis.anchor_selected === false
                      ? ` · candidate ${integerMetric(data.analysis.selected_index)} selected`
                      : ""}
                {data.analysis.work_complete === false ? " · work incomplete" : ""}
              </span>
            </div>
            <div className="xr-dim">
              applied rules:{" "}
              {data.analysis.applied_rules && data.analysis.applied_rules.length > 0
                ? data.analysis.applied_rules.join(", ")
                : "none"}
            </div>
            <div className="xr-dim">
              search {seconds(data.analysis.search_seconds)}
              {" · "}evaluation {seconds(data.analysis.evaluation_seconds)}
              {" · "}value evaluations {integerMetric(data.analysis.work?.value_evaluations)}
              {" · "}batches {integerMetric(data.analysis.work?.value_batches)}
            </div>
            <div className="xr-dim">
              sampling: worlds {integerMetric(data.analysis.sampling?.worlds)}
              {" · "}attempts {integerMetric(data.analysis.sampling?.sample_attempts)}
              {Object.entries(data.analysis.sampling ?? {})
                .filter(([key]) => key.endsWith("_delta"))
                .map(([key, value]) => (
                  <span key={key}>
                    {" · "}{key.slice(0, -"_delta".length)} {integerMetric(value)}
                  </span>
                ))}
            </div>
            <div className="xr-dim">
              admission:
              {Object.entries(data.analysis.admission ?? {}).map(([key, value]) => (
                <span key={key}>
                  {" · "}{key} {scalarText(value)}
                </span>
              ))}
            </div>
            <div className="xr-dim">
              candidates {integerMetric(data.analysis.candidate_count)}
              {data.analysis.candidates_truncated ? (
                <>
                  {" · "}
                  {data.analysis.candidate_count !== null && data.analysis.candidate_count !== undefined && data.candidates !== null
                    ? `${Math.max(0, data.analysis.candidate_count - data.candidates.length)} truncated`
                    : "unavailable truncated"}
                </>
              ) : null}
            </div>
            {Object.entries(data.analysis.stages ?? {}).map(([name, block]) => (
              <StageBlock key={name} name={name} block={block} />
            ))}
            {Object.entries(data.analysis.draws ?? {}).map(([name, table]) => (
              <div key={name} className="xr-dim">
                <span className="xr-label">{name}</span>
                {Object.entries(table).map(([stage, count]) => (
                  <span key={stage}>
                    {" · "}{stage} {integerMetric(count)}
                  </span>
                ))}
              </div>
            ))}
            </details>
          </div>
        ) : null}

        {data.analysis !== null && data.analysis !== undefined && !pv ? (
          <div className="xr-section">
            <div className="xr-head">play analysis</div>
            <div className="xr-dim">isolated current-state replay · not historical decision</div>
            {data.analysis.snapshot !== null && data.analysis.snapshot !== undefined ? (
              <div className="xr-dim">
                state trick {integerMetric(data.analysis.snapshot.trick_number)}
                {" · "}plays {integerMetric(data.analysis.snapshot.plays_in_trick)}
                {" · "}acting seat {integerMetric(data.analysis.snapshot.acting_seat)}
              </div>
            ) : null}
            <div className="xr-row">
              <span className="xr-label">policy</span>
              <span>{data.analysis.policy ?? "unavailable"}</span>
            </div>
            <div className="xr-row">
              <span className="xr-label">model backend</span>
              <span>{data.analysis.model?.backend ?? "unavailable"}</span>
            </div>
            <div className="xr-row">
              <span className="xr-label">package checkpoint</span>
              <span style={{ overflowWrap: "anywhere" }}>
                {data.analysis.model?.checkpoint_sha256 ?? "unavailable"}
              </span>
            </div>
            <div className="xr-row">
              <span className="xr-label">source checkpoint</span>
              <span style={{ overflowWrap: "anywhere" }}>
                {data.analysis.model?.source_checkpoint_sha256 ?? "unavailable"}
              </span>
            </div>
            <div className="xr-dim">
              recipe W={integerMetric(data.analysis.recipe?.worlds)}
              {" · "}K={integerMetric(data.analysis.recipe?.alternatives)}
              {" · "}N={integerMetric(data.analysis.recipe?.selection_worlds)}
              {" · "}R={integerMetric(data.analysis.recipe?.report_worlds_requested)}
            </div>
            <div className="xr-dim">
              W ranking worlds · K alternatives plus incumbent · N selection worlds · R report worlds
            </div>
            <div className="xr-dim">
              model score is not win probability; MC points use attacker perspective (defenders prefer fewer).
            </div>
            <div className="xr-dim">
              ranking {seconds(data.analysis.shortlist?.wall_seconds)}
              {" · "}search {seconds(data.analysis.search_seconds)}
              {" · "}evaluation {seconds(data.analysis.evaluation_seconds)}
            </div>
            <div className="xr-dim">
              rollouts: selection {integerMetric(data.analysis.work?.selection_rollouts)}
              {" · "}report {integerMetric(data.analysis.work?.report_rollouts)}
              {" · "}total {integerMetric(data.analysis.work?.total_rollouts)}
            </div>
            <div className="xr-dim">
              candidates {integerMetric(data.analysis.candidate_count)}
              {data.analysis.candidates_truncated ? (
                <>
                  {" · "}
                  {data.analysis.candidate_count !== null && data.analysis.candidate_count !== undefined && data.candidates !== null
                    ? `${Math.max(0, data.analysis.candidate_count - data.candidates.length)} truncated`
                    : "unavailable truncated"}
                </>
              ) : null}
            </div>
            {data.analysis.report !== null && data.analysis.report !== undefined ? (
              <>
                <div className="xr-row">
                  <span className="xr-label">report reason</span>
                  <span>{data.analysis.reason ?? "unavailable"}</span>
                </div>
                <div className="xr-dim">
                  gap {metric(data.analysis.report.gap)} acting-team points
                  {" · "}SE {metric(data.analysis.report.se)} acting-team points
                  {" · "}decision statistic {metric(data.analysis.report.statistic)} acting-team points
                  {" · "}min gain {metric(data.analysis.report.min_gain)} acting-team points
                </div>
                <div className="xr-dim">
                  rule {data.analysis.report.rule || "unavailable"}
                  {" · "}worlds {integerMetric(data.analysis.report.worlds)}
                  {" · "}complete {data.analysis.report.complete == null ? "unavailable" : String(data.analysis.report.complete)}
                  {" · "}gap is challenger minus incumbent, in acting-team points.
                </div>
              </>
            ) : (
              <div className="xr-dim">report unavailable · reason {data.analysis.reason ?? "unavailable"}</div>
            )}
          </div>
        ) : null}

        {data.bury !== null ? (
          <div className="xr-section">
            <div className="xr-head">
              kitty bury — {data.bury.policy} / {data.bury.mode}
              {data.bury.chooser ? ` / ${data.bury.chooser}` : ""}
            </div>
            <VerdictCard verdict={data.bury.verdict} valueLabel="value" />
            <div className="xr-dim">
              belief worlds{" "}
              {data.bury.belief === null || data.bury.belief === undefined
                ? "n/a"
                : `${data.bury.belief.bury_belief_worlds ? "on" : "off"} · fallbacks ${integerMetric(data.bury.belief.bury_belief_fallbacks)}${data.bury.belief.bury_belief_error ? ` (${data.bury.belief.bury_belief_error})` : ""} · ${metric(data.bury.belief.bury_belief_ms, 1)} ms`}
            </div>
            <div className="xr-row">
              <span className="xr-label">chosen</span>
              <span className="xr-cards">
                {data.bury.chosen.map((c, i) => <CodeSpan key={i} c={c} />)}
              </span>
              {data.bury.fallback ? <span className="xr-tag">fallback</span> : null}
            </div>
            <div className="xr-row">
              <span className="xr-label">reason</span>
              <span>{data.bury.reason}</span>
            </div>
            {data.bury.work === null ? (
              <div className="xr-dim">heuristic decision — no rollout search</div>
            ) : data.bury.chooser === "wide_value" ? (
              <div className="xr-dim">
                {integerMetric(data.bury.candidate_count)} candidates scored on{" "}
                {integerMetric(data.bury.work.worlds_used)}/{integerMetric(data.bury.work.worlds_requested)} worlds
                {" · "}{integerMetric(data.bury.model_positions)} value positions · no MC rollouts
                {" · "}{data.bury.search_secs.toFixed(3)}s
                {" · "}margin {signed(data.bury.margin)} · vs incumbent {signed(data.bury.gap_vs_incumbent)}
                {data.bury.candidates_truncated
                  ? ` · top ${data.bury.candidates.length} listed`
                  : ""}
              </div>
            ) : (
              <div className="xr-dim">
                {data.bury.work.worlds_used ?? 0}/{data.bury.work.worlds_requested ?? 0} worlds
                {" · "}{data.bury.work.candidate_rollouts ?? 0} candidate rollouts
                {" · "}{data.bury.search_secs.toFixed(3)}s
                {data.bury.work.complete === false ? " · underfilled" : ""}
              </div>
            )}
            {data.bury.sampler_delta !== null ? (
              <div className="xr-dim">
                sampler: {data.bury.sampler_delta.accepted_worlds ?? 0} accepted /
                {" "}{data.bury.sampler_delta.sample_attempts ?? 0} attempts
                {" · "}{data.bury.sampler_delta.failed_worlds ?? 0} failed
                {" · "}{data.bury.sampler_delta.rejected_worlds ?? 0} rejected
              </div>
            ) : null}
            <table className="xr-table">
              <thead>
                <tr>
                  <th>bury</th>
                  {data.bury.chooser === "wide_value" ? (
                    <>
                      <th>rank</th>
                      <th>value</th>
                      <th>to next</th>
                    </>
                  ) : (
                    <th>banker avg</th>
                  )}
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {data.bury.candidates.map((cand, i) => (
                  <tr key={i} className={cand.bot_buries ? "bot" : ""}>
                    <td>
                      {cand.cards.map((c, j) => (
                        <CodeSpan key={j} c={c} />
                      ))}
                    </td>
                    {data.bury!.chooser === "wide_value" ? (
                      <>
                        <td className="xr-num">{integerMetric(cand.rank)}</td>
                        <td className="xr-num">{signed(cand.value)}</td>
                        <td className="xr-num">{signed(cand.margin_to_next)}</td>
                      </>
                    ) : (
                      <td className="xr-num">
                        {cand.banker_avg === null ? "—" : cand.banker_avg.toFixed(1)}
                      </td>
                    )}
                    <td>
                      {cand.incumbent ? <span className="xr-tag">incumbent</span> : null}
                      {cand.raw_winner ? <span className="xr-tag">raw best</span> : null}
                      {cand.bot_buries ? <span className="xr-tag bot">BOT</span> : null}
                      {cand.sources.length > 0 ? (
                        <span className="xr-tag" title={cand.sources.join(", ")}>
                          {cand.sources.join("+")}
                        </span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : declaring ? null : (
          <div className="xr-section">
            <div className="xr-head">play candidates</div>
            {data.candidates === null ? (
              <div className="xr-dim">press x on your play turn for candidate analysis</div>
            ) : (
              <table className="xr-table">
                <thead>
                  <tr>
                    <th>play</th>
                    <th>values</th>
                    <th>markers</th>
                  </tr>
                </thead>
                <tbody>
                  {data.candidates.map((cand, i) => (
                    <tr key={i} className={cand.bot_plays ? "bot" : ""}>
                      <td>
                        {cand.play.map((c, j) => (
                          <CodeSpan key={j} c={c} />
                        ))}
                      </td>
                      {pv ? (
                        <td>
                          <div>value · expected signed levels (acting team): {metric(cand.acting_team_levels, 3)}</div>
                          {cand.search_value !== undefined ? <div>search value (before exact): {metric(cand.search_value, 3)}</div> : null}
                          {cand.exact_score !== undefined ? <div>exact follow score: {metric(cand.exact_score, 3)}</div> : null}
                          {cand.lead_confirm_delta !== undefined ? (
                            <div>lcc delta vs search lead: {signed(cand.lead_confirm_delta)} ± {metric(cand.lead_confirm_se, 3)}</div>
                          ) : null}
                          <div>policy log-odds: {metric(cand.policy_log_odds, 2)}</div>
                          <div>worlds: {integerMetric(cand.selection_worlds)}{cand.rank ? ` · rank ${cand.rank}` : ""}</div>
                        </td>
                      ) : (
                        <td>
                          <div>MC avg · final attacker points: {metric(cand.attackers_avg)}</div>
                          <div>model · expected signed levels (acting team): {metric(cand.model_score)}</div>
                          <div>paired SE vs incumbent: {metric(cand.paired_se_vs_incumbent)}</div>
                          <div>selection worlds: {integerMetric(cand.selection_worlds)}</div>
                          <div>individual SE: {metric(cand.se)}</div>
                        </td>
                      )}
                      <td>
                        {cand.old_ballot === true ? <Flag>old ballot</Flag> : null}
                        {cand.incumbent === true || (i === 0 && cand.heuristic_pick === true) ? (
                          <Flag>incumbent</Flag>
                        ) : null}
                        {cand.anchor === true && cand.heuristic_pick !== true ? <Flag>anchor</Flag> : null}
                        {cand.model_nominated === true ? <Flag>model nominated</Flag> : null}
                        {cand.heuristic_pick === true ? <Flag>heuristic</Flag> : null}
                        {cand.report_finalist === true ? <Flag>report finalist</Flag> : null}
                        {cand.selected === true ? <Flag>selected</Flag> : null}
                        {cand.forced_component === true ? <Flag>forced component</Flag> : null}
                        {cand.lead_confirm_challenger === true ? <Flag>lcc confirmed</Flag> : null}
                        {cand.singleton_added === true ? <Flag>sc8 admitted</Flag> : null}
                        {cand.bot_plays === true ? <span className="xr-tag bot">chosen</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </>
    );
  }

  return (
    <div className="xray-panel" style={{ width: 680 }}>
      <div className="xr-titlebar">
        <span>
          xray — {room} seat {seat}
        </span>
        <button className="xr-close" onClick={onClose} title="Close (or press x)">
          ×
        </button>
      </div>
      {body}
    </div>
  );
}
