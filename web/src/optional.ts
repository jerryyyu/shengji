import { lazy } from "react";
import type { ComponentType } from "react";

/** A part of a page kept in a file of its own, which the page stands without:
 *  where the file does not arrive (a dropped connection, a page older than
 *  the server's files) nothing is drawn in its place. A bare `lazy` would
 *  take the whole page down with it. */
export const optional = <P extends object>(load: () => Promise<{ default: ComponentType<P> }>) =>
  lazy(() => load().catch((): { default: ComponentType<P> } => ({ default: () => null })));
