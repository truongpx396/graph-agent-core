import { useSyncExternalStore } from "react";

// Which page is showing. The address's fragment carries it, so a page can be linked to and the back button works, and no server route is needed
// (the `web` service and `make serve` both answer only `/`). What asks for the person (Needs you) and what a pipeline started (System runs) are pages here, not
// parts of the sidebar, so the sidebar keeps its room for the domain and the person's own conversations (specs/034, Part 5; CHANNEL_PATTERNS.md 221).
export type View = "chat" | "needs-you" | "runs" | "controls" | "connectors" | "apps" | "knowledge";

const HASH: Record<View, string> = { chat: "", "needs-you": "#/needs-you", runs: "#/runs", controls: "#/controls", connectors: "#/connectors", apps: "#/apps", knowledge: "#/knowledge" };
/** What the bar above a page calls it. The chat's names the open conversation instead. */
export const PAGE_TITLE: Record<Exclude<View, "chat">, string> = { "needs-you": "Needs you", runs: "System runs", controls: "Payment controls", connectors: "Slack notices", apps: "Apps", knowledge: "Knowledge pages" };
const PAGES = Object.keys(HASH) as View[];

// These carry more after their name (`#/apps?q=mail`, `#/apps/gmail`, `#/knowledge/pages/<id>`: each feature's own route.ts), so they are matched by prefix.
const DEEP: ReadonlySet<View> = new Set(["apps", "knowledge"]);
const isAt = (view: View, hash: string) => hash === HASH[view] || (DEEP.has(view) && (hash.startsWith(`${HASH[view]}?`) || hash.startsWith(`${HASH[view]}/`)));
const read = (): View => PAGES.find((view) => view !== "chat" && isAt(view, window.location.hash)) ?? "chat";
const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

export const useView = (): View => useSyncExternalStore(subscribe, read, () => "chat");

export function showView(view: View): void {
  window.location.hash = HASH[view];
}
