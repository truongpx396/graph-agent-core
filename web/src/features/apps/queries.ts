import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { changeAccount, chooseAccount, connectApp, disconnectAccount, getApp, listApps, listChoices, reconnectAccount } from "./api";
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

/** Connect an account. A sign-in page is followed at once (the page leaves); an account connected by secret rereads the app and the catalog. */
export function useConnect(appId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Parameters<typeof connectApp>[1]) => connectApp(appId, body),
    onSuccess: (result) => {
      if ("authorize_url" in result) window.location.assign(result.authorize_url);
      else void client.invalidateQueries({ queryKey: [APPS_KEY] });
    },
  });
}

/** The accounts one sign-in gave, and picking one. A key that ran out is not asked for again: the answer cannot change. */
export function useChoices(appId: string, key: string, enabled: boolean) {
  const scope = useScope();
  const client = useQueryClient();
  return {
    list: useQuery({ queryKey: [APPS_KEY, ...scope, "choices", appId, key], queryFn: () => listChoices(appId, key), enabled, retry: false, staleTime: Infinity }),
    pick: useMutation({
      mutationFn: (accountId: string) => chooseAccount(appId, key, accountId),
      onSuccess: () => client.invalidateQueries({ queryKey: [APPS_KEY, ...scope, "app", appId] }),
    }),
  };
}

export type Disconnected = Awaited<ReturnType<typeof disconnectAccount>>;

/** Rename, choose, reconnect and disconnect one account. A change rereads the app and the catalog; a failed one does too, since a 404 means it is already gone. */
export function useManageAccount(appId: string) {
  const client = useQueryClient();
  const reread = () => client.invalidateQueries({ queryKey: [APPS_KEY] });
  return {
    change: useMutation({ mutationKey: [APPS_KEY, appId, "change"], mutationFn: changeAccount, onSettled: reread }),
    reconnect: useMutation({ mutationFn: reconnectAccount, onSuccess: (started) => window.location.assign(started.authorize_url) }),
    disconnect: useMutation({ mutationFn: disconnectAccount, onSettled: reread }),
  };
}
