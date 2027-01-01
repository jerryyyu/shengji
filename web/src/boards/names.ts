import { locale } from "../i18n";
import type { Names } from "./types";

export const nameOf = (n: Names): string => ({ en: n.en, "zh-Hans": n.zh, "zh-Hant": n.hant })[locale()];
