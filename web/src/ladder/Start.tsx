import { useEffect, useRef, useState } from "react";
import { useT } from "../i18n";
import type { MessageKey } from "../i18n";
import SiteFrame from "./SiteFrame";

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

function CopyBox({ text, what, prompt = false }: { text: string; what: string; prompt?: boolean }) {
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
  return <div className={prompt ? "copy-box prompt" : "copy-box"}>
    {prompt ? <p>{text}</p> : <pre><code>{text}</code></pre>}
    <button type="button" onClick={copy} aria-label={t("watch.copyWhat", { what })} aria-live="polite">
      {t(copied ? "watch.copied" : "watch.copy")}
    </button>
  </div>;
}

function Steps({ steps, join = false }: { steps: Step[]; join?: boolean }) {
  const t = useT();
  return <ol className={join ? "steps join" : "steps"}>{steps.map(step => <li key={step.name}>
    <h3>{t(step.name)}</h3>
    {step.code && <CopyBox text={step.code} what={t(step.name)} />}
    <p>{t(step.note)}</p>
    {step.extra && <p>{t(step.extra)}</p>}
  </li>)}</ol>;
}

export default function Start() {
  const t = useT();
  return <SiteFrame back>
    <h1>{t("watch.build")} <small>{t("watch.beta")}</small></h1>
    <p className="lead">{t("watch.buildLead")}</p>
    <a className="action" href={REPO}>{t("watch.buildCode")}</a>
    <h2>{t("watch.buildAgent")}</h2>
    <CopyBox text={t("watch.buildPrompt")} what={t("watch.buildAgent")} prompt />
    <p>{t("watch.buildPaste")}</p>
    <h2>{t("watch.buildSteps")}</h2>
    <Steps steps={STEPS.slice(0, JOIN_AT)} />
    <h2>{t("watch.join")}</h2>
    <p>{t("watch.joinNote")}</p>
    <Steps steps={STEPS.slice(JOIN_AT)} join />
    <ul>{LINKS.map(link => <li key={link.href}>
      <a href={link.href}><strong>{t(link.name)}</strong><span aria-hidden="true">›</span></a>
    </li>)}</ul>
  </SiteFrame>;
}
