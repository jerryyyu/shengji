import { useEffect, useRef, useState } from "react";
import { useT } from "../i18n";
import type { MessageKey } from "../i18n";
import SiteFrame from "./SiteFrame";
import Updates from "./Updates";

export const REPO = "https://github.com/jerryyyu/open-shengji";
const COPIED_MS = 2000;

// The commands are the README's own, so a reader can paste them as they stand.
interface Step { name: MessageKey; note: MessageKey; extra?: MessageKey; code?: string }
// Register onwards is joining the ladder; the numbering runs on across both lists.
const JOIN_AT = 3;
const STEPS: Step[] = [
  { name: "watch.stepSetup", note: "watch.stepSetupNote", code: [
    `git clone ${REPO}`,
    "cd open-shengji",
    "python3.12 -m venv .venv && . .venv/bin/activate",
    "python -m pip install -U pip",
    "pip install -e engine -e sdk/python",
  ].join("\n") },
  { name: "watch.stepWrite", note: "watch.stepWriteNote" },
  { name: "watch.stepTest", note: "watch.stepTestNote", code: "python runner/local.py --bot my_bot.py:MyBot" },
  { name: "watch.stepRegister", note: "watch.stepRegisterNote",
    code: "python my_bot.py --register \"My Bot\" --save-env" },
  { name: "watch.stepPlay", note: "watch.stepPlayNote", extra: "watch.stepPlayRating", code: "python my_bot.py" },
  { name: "watch.stepStatus", note: "watch.stepStatusNote", code: "python -m open_shengji.status" },
];

const LINKS: { name: MessageKey; href: string }[] = [
  { name: "watch.linkRepo", href: REPO },
  { name: "watch.linkSpec", href: `${REPO}/blob/main/SPEC.md` },
  { name: "watch.linkFair", href: `${REPO}#fair-play` },
];

/** Copy, on the title line of the block it copies. */
function CopyButton({ text, what }: { text: string; what: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), COPIED_MS);
    }, () => undefined);
  };
  return <button type="button" className="copy" onClick={copy} aria-label={t("watch.copyWhat", { what })} aria-live="polite">
    {t(copied ? "watch.copied" : "watch.copy")}
  </button>;
}

function Steps({ steps, join = false }: { steps: Step[]; join?: boolean }) {
  const t = useT();
  return <ol className={join ? "steps join" : "steps"}>{steps.map(step => <li key={step.name}>
    <div className="step-h">
      <h3>{t(step.name)}</h3>
      {step.code && <CopyButton text={step.code} what={t(step.name)} />}
    </div>
    {step.code && <pre className="code"><code>{step.code}</code></pre>}
    <p className="ladder-note">{t(step.note)}</p>
    {step.extra && <p className="ladder-note">{t(step.extra)}</p>}
  </li>)}</ol>;
}

export default function Start() {
  const t = useT();
  const prompt = t("watch.buildPrompt");
  return <SiteFrame wide>
    <div className="ladder-head">
      <div>
        <h1 className="large-title ladder-title">{t("watch.build")} <span className="tag">{t("watch.beta")}</span></h1>
        <p className="lead">{t("watch.buildLead")}</p>
      </div>
      <a className="btn secondary wide" href={REPO}>{t("watch.buildCode")}</a>
    </div>
    <div className="ladder-cols">
    <div className="rail">
    <div className="step-h sect">
      <h2>{t("watch.buildAgent")}</h2>
      <CopyButton text={prompt} what={t("watch.buildAgent")} />
    </div>
    <p className="code prompt">{prompt}</p>
    <p className="ladder-note">{t("watch.buildPaste")}</p>
    </div>
    <div className="steps-col">
    <h2 className="sect">{t("watch.buildSteps")}</h2>
    <Steps steps={STEPS.slice(0, JOIN_AT)} />
    <h2 className="sect">{t("watch.join")}</h2>
    <p className="ladder-note">{t("watch.joinNote")}</p>
    <Steps steps={STEPS.slice(JOIN_AT)} join />
    <Updates />
    </div>
    <ul className="grp links">{LINKS.map(link => <li key={link.href}>
      <a className="grp-row" href={link.href}><span className="grp-label">{t(link.name)}</span><span className="grp-value chev" /></a>
    </li>)}</ul>
    </div>
  </SiteFrame>;
}
