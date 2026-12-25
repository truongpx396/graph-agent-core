import { useSyncExternalStore } from "react";

// Which page is showing. The address's fragment carries it, so a page can be linked to and the back button works, and no server route is needed
// (the `web` service and `make serve` both answer only `/`). What asks for the person (Needs you, Notices) is a page here, not a part of the sidebar, so the
// sidebar keeps its room for the domain and the conversations (specs/034, Part 5).
export type View = "chat" | "needs-you" | "notices" | "controls" | "connectors" | "apps";

const HASH: Record<View, string> = { chat: "", "needs-you": "#/needs-you", notices: "#/notices", controls: "#/controls", connectors: "#/connectors", apps: "#/apps" };
const PAGES = Object.keys(HASH) as View[];

// The Apps pages carry more after their name (`#/apps?q=mail`, `#/apps/gmail`: features/apps/route.ts), so they are matched by prefix.
const isApps = (hash: string) => hash === HASH.apps || hash.startsWith(`${HASH.apps}?`) || hash.startsWith(`${HASH.apps}/`);
const read = (): View => {
  const hash = window.location.hash;
  return isApps(hash) ? "apps" : (PAGES.find((view) => view !== "chat" && view !== "apps" && HASH[view] === hash) ?? "chat");
};
const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

export const useView = (): View => useSyncExternalStore(subscribe, read, () => "chat");

export function showView(view: View): void {
  window.location.hash = HASH[view];
}
