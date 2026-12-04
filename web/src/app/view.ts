import { useSyncExternalStore } from "react";

// Which page is showing. The address's fragment carries it, so a page can be linked to and the back button works, and no server route is needed
// (the `web` service and `make serve` both answer only `/`).
export type View = "chat" | "connectors";

const HASH: Record<View, string> = { chat: "", connectors: "#/connectors" };

const read = (): View => (window.location.hash === HASH.connectors ? "connectors" : "chat");
const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

export const useView = (): View => useSyncExternalStore(subscribe, read, () => "chat");

export function showView(view: View): void {
  window.location.hash = HASH[view];
}
