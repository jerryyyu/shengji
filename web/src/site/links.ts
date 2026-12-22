import type { Locale } from "../i18n/locale";

/** The guides hub in the reader's language: each language has its own. */
export const GUIDES_PATH: Record<Locale, string> = { en: "/guides", "zh-Hans": "/zh/guides", "zh-Hant": "/zh-hant/guides" };

/** The rules page in the reader's language. */
export const RULES_PATH: Record<Locale, string> = { en: "/rules", "zh-Hans": "/rules/zh", "zh-Hant": "/rules/zh-hant" };

/** The Play tab's link to the bot ladder waits for the ladder's announcement;
 *  the site pages' header and footer link it already. */
export const LADDER_ON_HOME = false;
