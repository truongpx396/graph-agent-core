import { type AppAccount, type AppConnectStarted, type AppDetail, type AppList, apiJson } from "@/shared/api";
import type { Tab } from "./route";

export function listApps({ q, category, tab }: { q: string; category: string | null; tab: Tab }) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (category) params.set("category", category);
  if (tab !== "all") params.set("tab", tab);
  const query = params.toString();
  return apiJson<AppList>(query ? `/v1/apps?${query}` : "/v1/apps");
}

export const getApp = (appId: string) => apiJson<AppDetail>(`/v1/apps/${encodeURIComponent(appId)}`);

/** An OAuth app answers with the provider's sign-in page (and sets the cookie that binds it to this browser); a secret app with the account. */
export const connectApp = (appId: string, body: { scope: "personal" | "team"; return_to: string; secret?: string }) =>
  apiJson<AppConnectStarted | AppAccount>(`/v1/apps/${encodeURIComponent(appId)}/connections`, { method: "POST", json: body });
