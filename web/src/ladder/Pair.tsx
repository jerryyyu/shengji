import { useT } from "../i18n";
import type { Seat } from "./data";

/** A team's two names; a bot beside itself is named once. A name breaks across lines only when it has to. */
export default function Pair({ seats, team }: { seats: Seat[]; team: number }) {
  const t = useT();
  const [a, b] = [seats[team], seats[team + 2]];
  if (a.bot_id !== undefined && a.bot_id === b.bot_id) return <span className="nm"><bdi>{a.name}</bdi> ×2</span>;
  const [before, between, after] = t("watch.partnership", { a: "\n", b: "\n" }).split("\n");
  return <>{before}<bdi className="nm">{a.name}</bdi>{between}<bdi className="nm">{b.name}</bdi>{after}</>;
}
