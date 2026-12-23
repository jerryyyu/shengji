import type { AuthUser } from "./auth";
import { parseUpdate, type AppUpdate } from "./appUpdate";
import { COMPANION_MODES } from "./companion/look";
import type { CompanionMode } from "./companion/look";

/** The features the server turned on, when any. */
export function featuresOf(raw: AuthUser["features"]): Pick<AuthUser, "features"> {
  const on = (["collection", "store", "boards", "sounds"] as const).filter((f) => raw?.[f] === true);
  return on.length ? { features: Object.fromEntries(on.map((f) => [f, true])) } : {};
}

/** The display-name default for a signed-in player who typed none. */
export function firstName(name: string | null | undefined): string {
  const trimmed = (name ?? "").trim();
  if (!trimmed) return "";
  return trimmed.split(/\s+/)[0].slice(0, 20);
}

/** The `/api/me` body as the server sends it; older servers lack the two
 *  display-name fields and the round count, so those are filled in here. */
export function toUser(body: Partial<AuthUser> & { name: string; email: string }): AuthUser {
  return {
    name: body.name,
    email: body.email,
    picture: body.picture ?? null,
    display_name: body.display_name ?? null,
    name_shown: body.name_shown ?? firstName(body.name),
    rounds_played: typeof body.rounds_played === "number" ? body.rounds_played : null,
    ...(typeof body.linked === "boolean" ? { linked: body.linked } : {}),
    ...(typeof body.look === "string" ? { look: body.look } : {}),
    ...(typeof body.ranked_wins === "number" ? { ranked_wins: body.ranked_wins } : {}),
    ...(typeof body.ranked_games === "number" ? { ranked_games: body.ranked_games } : {}),
    ...(Array.isArray(body.looks) ? { looks: body.looks } : {}),
    ...(Array.isArray(body.recent_looks)
      ? { recent_looks: body.recent_looks.filter((l) => typeof l === "string") } : {}),
    ...(COMPANION_MODES.includes(body.companions as CompanionMode) ? { companions: body.companions } : {}),
    ...(Array.isArray(body.products) ? { products: body.products.filter((p) => typeof p === "string") } : {}),
    ...(body.purchased_on && typeof body.purchased_on === "object"
      ? { purchased_on: Object.fromEntries(Object.entries(body.purchased_on)
            .filter(([p, d]) => typeof p === "string" && typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d))) }
      : {}),
    ...(Array.isArray(body.gifts) ? { gifts: body.gifts.filter((p) => typeof p === "string") } : {}),
    ...(typeof body.gift_waiting === "string" ? { gift_waiting: body.gift_waiting } : {}),
    ...(typeof body.gift_id === "string" ? { gift_id: body.gift_id } : {}),
    ...(typeof body.gift_preview === "string" ? { gift_preview: body.gift_preview } : {}),
    ...(typeof body.store_token === "string" && body.store_token ? { store_token: body.store_token } : {}),
    ...(typeof body.board === "string" ? { board: body.board } : {}),
    ...(Array.isArray(body.boards_soon) ? { boards_soon: body.boards_soon.filter((b) => typeof b === "string") } : {}),
    ...(Array.isArray(body.boards_preview) ? { boards_preview: body.boards_preview.filter((b) => typeof b === "string") } : {}),
    ...featuresOf(body.features),
  };
}

/** What `/api/auth/config` may say is on for everyone, guests included: the
 *  Collection; the store; the table boards, and those not on sale yet; Classic
 *  Felt's lamp and deck; the sound a toy on a board makes when it is
 *  tapped; the app version to update to; and that the app's own account may be
 *  made by a Use (`store/firstUse.ts`) and may buy (`store/ownBuyer.ts`). What it does not say is undefined, so a later answer takes back an
 *  earlier one. */
const EVERYONE = ["collection", "store", "boards", "classic", "sounds", "device_use", "device_buy"] as const;
export type ForEveryone = Partial<Record<(typeof EVERYONE)[number], true | undefined>> & { boards_soon?: string[] | undefined; app_update?: AppUpdate | undefined };
export const forEveryone = (raw: Partial<Record<string, unknown>>): ForEveryone =>
  ({ ...Object.fromEntries(EVERYONE.map((f) => [f, raw[f] === true || undefined])),
     boards_soon: Array.isArray(raw.boards_soon) ? raw.boards_soon.filter((b) => typeof b === "string") : undefined,
     app_update: parseUpdate(raw.app_update) });
