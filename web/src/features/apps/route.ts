import { useSyncExternalStore } from "react";

// Where in the Apps pages the person is. The address's fragment carries it, like every page here (app/view.ts): `#/apps`, `#/apps?q=mail&tab=connected`,
// `#/apps/gmail`. So a search, a tab and an app can be linked to, and the back button works.
export type Tab = "all" | "connected" | "shared";
export type AppsRoute = { page: "list"; q: string; category: string | null; tab: Tab } | { page: "app"; appId: string };

const TABS = new Set<string>(["all", "connected", "shared"]);

export function readRoute(hash: string = window.location.hash): AppsRoute {
  const [path = "", query = ""] = hash.split("?");
  const id = /^#\/apps\/([a-z][a-z0-9]{1,31})$/.exec(path)?.[1];
  if (id) return { page: "app", appId: id };
  const params = new URLSearchParams(query);
  const tab = params.get("tab");
  return { page: "list", q: params.get("q") ?? "", category: params.get("category"), tab: tab !== null && TABS.has(tab) ? (tab as Tab) : "all" };
}

export function listHash({ q, category, tab }: { q: string; category: string | null; tab: Tab }): string {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (category) params.set("category", category);
  if (tab !== "all") params.set("tab", tab);
  const query = params.toString();
  return query ? `#/apps?${query}` : "#/apps";
}

export const appHash = (appId: string) => `#/apps/${appId}`;

const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

/** The route, re-read when the fragment changes. The snapshot is the string, so React sees the same value until it does. */
export function useAppsRoute(): AppsRoute {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => "");
  return readRoute(hash);
}

/** A new history entry: opening an app, changing tab or category. */
export function go(hash: string): void {
  window.location.hash = hash;
}

/** The same entry, rewritten: each letter typed in the search should not be a step back. `replaceState` sends no event, so one is sent. */
export function replace(hash: string): void {
  window.history.replaceState(window.history.state, "", hash);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}
