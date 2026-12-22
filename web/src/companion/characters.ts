// One product unlocks every colour of its character, in palette order.
import { CAT_COLOURS, DRAGON_COLOURS, FOX_COLOURS, LAMB_COLOURS, LION_COLOURS, PANDA_COLOURS, RABBIT_COLOURS } from "./storePalette";
import type { CatColourId, DragonColourId, FoxColourId, LambColourId, LionColourId, PandaColourId, RabbitColourId } from "./storePalette";

export type SoldKind = "lamb" | "panda" | "cat" | "lion" | "rabbit" | "fox" | "dragon";

export const SOLD_COLOURS = { lamb: LAMB_COLOURS, panda: PANDA_COLOURS, cat: CAT_COLOURS, lion: LION_COLOURS,
  rabbit: RABBIT_COLOURS, fox: FOX_COLOURS, dragon: DRAGON_COLOURS } as const;

export type SoldColourId = LambColourId | PandaColourId | CatColourId | LionColourId | RabbitColourId | FoxColourId | DragonColourId;

/** The App Store product of each character on sale. */
export const SOLD_PRODUCTS: Record<SoldKind, string> = {
  lamb: "com.jerryyu.shengji.companion.lamb",
  panda: "com.jerryyu.shengji.companion.panda",
  cat: "com.jerryyu.shengji.companion.cat",
  lion: "com.jerryyu.shengji.companion.lion",
  rabbit: "com.jerryyu.shengji.companion.rabbit",
  fox: "com.jerryyu.shengji.companion.fox",
  dragon: "com.jerryyu.shengji.companion.dragon",
};

/** Each store character's own name. */
export const STORE_NAMES: Record<SoldKind, { en: string; zh: string; hant: string }> = {
  lamb: { en: "Spring Lamb", zh: "小羊", hant: "小羊" },
  panda: { en: "Baby Panda", zh: "熊猫宝宝", hant: "熊貓寶寶" },
  rabbit: { en: "Jade Rabbit", zh: "玉兔", hant: "玉兔" },
  cat: { en: "Lucky Cat", zh: "招财猫", hant: "招財貓" },
  fox: { en: "Fortune Fox", zh: "福狐", hant: "福狐" },
  lion: { en: "Dancing Lion", zh: "醒狮", hant: "醒獅" },
  dragon: { en: "Little Dragon", zh: "小龙", hant: "小龍" },
};
