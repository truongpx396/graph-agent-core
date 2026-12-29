import { type AppAccount, type AppChoices, type AppConnectStarted, type AppDetail, type AppDisconnected, type AppList, apiJson } from "@/shared/api";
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

const choice = (appId: string, key: string) => `/v1/apps/${encodeURIComponent(appId)}/choices/${encodeURIComponent(key)}` as const;
export const listChoices = (appId: string, key: string) => apiJson<AppChoices>(choice(appId, key));
export const chooseAccount = (appId: string, key: string, accountId: string) =>
  apiJson<AppAccount>(choice(appId, key), { method: "POST", json: { account_id: accountId } });

const connection = (id: string) => `/v1/apps/connections/${encodeURIComponent(id)}` as const;

export const changeAccount = ({ id, ...body }: { id: string; label?: string | null; in_use?: true }) =>
  apiJson<AppAccount>(connection(id), { method: "PATCH", json: body });
export const reconnectAccount = ({ id, ...body }: { id: string; return_to: string }) =>
  apiJson<AppConnectStarted>(`${connection(id)}/reconnect`, { method: "POST", json: body });
export const disconnectAccount = (id: string) => apiJson<AppDisconnected>(connection(id), { method: "DELETE" });
