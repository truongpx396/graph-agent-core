import { type AppDetail, type AppList, apiJson } from "@/shared/api";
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
