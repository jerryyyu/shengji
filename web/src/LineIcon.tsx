import { filled, LINE_ICONS, type LineIconName } from "./lineIcons";

/** One of the app's line icons (lineIcons.ts), sized by its class and drawn
 *  in the surrounding text's colour. */
export function LineIcon({ name, className = "line-icon" }: { name: LineIconName; className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill={filled(name) ? "currentColor" : "none"}
         stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={LINE_ICONS[name]} />
    </svg>
  );
}
