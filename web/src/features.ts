import type { AuthUser } from "./auth";

/** The features the server turned on, when any. */
export function featuresOf(raw: AuthUser["features"]): Pick<AuthUser, "features"> {
  const on = (["collection", "store", "boards"] as const).filter((f) => raw?.[f] === true);
  return on.length ? { features: Object.fromEntries(on.map((f) => [f, true])) } : {};
}
