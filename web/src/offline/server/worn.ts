// What a person at a table this device serves is seen in: the companion look
// and the ring of the board their own phone sent with its join.
import { deviceRing, ringOf } from "../../boards/own";
import { DEFAULT_LOOK, lookId, parseLook } from "../../companion/look";
import { deviceLook } from "../../companion/own";

/** What a phone sends of its player; no ring for a board without one. */
export interface Worn { look: string; ring?: string | undefined }

/** This device's player's. */
export const deviceWorn = (): Worn => ({ look: deviceLook(), ring: deviceRing() });

/** The look a join or create names, held to the looks this client draws: an
 *  unknown one is the default, and none (an older build) is null. No server
 *  checks ownership here, so a look is the device's own word, as its name is. */
export function joinLook(raw: unknown): string | null {
  return typeof raw === "string" ? lookId(parseLook(raw)) : null;
}

/** What a join or create says its player wears; its ring is held to those this client draws. */
export const joinWorn = (msg: Record<string, unknown>) => ({ look: joinLook(msg.look), ring: ringOf(msg.ring) });

/** The seat's fields for a person's look (the default where their device sent
 *  none) and ring; a bot shows an initial (a null look), and it has no ring,
 *  nor has a seat its person left, as online. */
export function seatWorn(sd: { isBot: boolean; leftByChoice: boolean; look: string | null; ring: string | undefined }): { look: string | null; ring?: string } {
  if (sd.isBot) return { look: null };
  return { look: sd.look ?? DEFAULT_LOOK, ...(sd.ring === undefined || sd.leftByChoice ? {} : { ring: sd.ring }) };
}
