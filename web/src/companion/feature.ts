// Whether the current viewer is shown the Collection and the companion
// portraits (the server's `features.collection`, or the Collection on for
// everyone). Everyone else sees the home screen and avatars without them.
import { collectionShown, useAuth } from "../auth";
import { bundledPage } from "../bundledPage";

export function useCollection(): boolean {
  return collectionShown(useAuth());
}

/** Whether companions are drawn: with the Collection, and on the app's
 *  bundled page, which has no server to say so and no Collection to open. */
export const useCompanions = (): boolean => useCollection() || bundledPage();
