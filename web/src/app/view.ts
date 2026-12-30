import { useSyncExternalStore } from "react";

// Which page is showing. The address's fragment carries it, so a page can be linked to and the back button works, and no server route is needed
// (the `web` service and `make serve` both answer only `/`). What asks for the person (Needs you) and what a pipeline started (System runs) are pages here, not
// parts of the sidebar, so the sidebar keeps its room for the domain and the person's own conversations (specs/034, Part 5; CHANNEL_PATTERNS.md 221).
export type View = "chat" | "needs-you" | "runs" | "unanswered" | "controls" | "connectors" | "apps";

const HASH: Record<View, string> = { chat: "", "needs-you": "#/needs-you", runs: "#/runs", unanswered: "#/unanswered", controls: "#/controls", connectors: "#/connectors", apps: "#/apps" };
/** What the bar above a page calls it. The chat's names the open conversation instead. */
export const PAGE_TITLE: Record<Exclude<View, "chat">, string> = { "needs-you": "Needs you", runs: "System runs", unanswered: "Unanswered questions", controls: "Payment controls", connectors: "Slack notices", apps: "Apps" };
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
