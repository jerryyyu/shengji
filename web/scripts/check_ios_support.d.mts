export interface Use { name: string; at: string; since: number; file?: string }
export function deploymentTarget(pbxproj: string): number;
export function scanCss(text: string, least: number): Use[];
export function scanJs(text: string, least: number): Use[];
export function judge(found: Use[], allowed?: Record<string, { why: string; max?: number; in?: string }>):
  { refused: [string, Use[]][]; unused: string[] };
