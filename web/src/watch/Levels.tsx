import { useT } from "../i18n";
import type { GameState } from "../protocol";

/** The level each team plays this round at, its dot the colour of the team's seats. */
export default function Levels({ state }: { state: GameState }) {
  const t = useT();
  const names = (team: number) => state.players.filter(p => p.seat % 2 === team).map(p => p.name);
  return ([0, 1] as const).map(team => {
    const [a, b] = names(team);
    const label = `${t("watch.partnership", { a, b })}: ${t("watch.onLevel", { level: state.levels[team] })}`;
    return <span key={team} className={`chip level-chip watch-level team${team}`} title={label}>
      <span className={`team-dot t${team}`} aria-hidden="true" />
      <span className="sr-only">{label}</span>
      <span className="level-value" aria-hidden="true">{state.levels[team]}</span>
    </span>;
  });
}
