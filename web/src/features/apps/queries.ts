import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { getApp, listApps } from "./api";
import type { Tab } from "./route";

export const APPS_KEY = "apps";

/** Which accounts a person sees is theirs and their team's, so the cache key names who is asking. */
function useScope() {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return [tenant, principal] as const;
}

/** The catalog. The previous answer stays on screen while a new search loads, so the grid does not flash empty at each letter. */
export function useApps(filters: { q: string; category: string | null; tab: Tab }, enabled: boolean) {
  const scope = useScope();
  return useQuery({ queryKey: [APPS_KEY, ...scope, filters], queryFn: () => listApps(filters), enabled, placeholderData: keepPreviousData });
}

export function useApp(appId: string, enabled: boolean) {
  const scope = useScope();
  return useQuery({ queryKey: [APPS_KEY, ...scope, "app", appId], queryFn: () => getApp(appId), enabled });
}
