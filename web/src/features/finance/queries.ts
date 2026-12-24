import { useQuery } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { getOverview } from "./api";

export const OVERVIEW_KEY = "finance-overview";
/** The page is read when opened and again each minute while it is: a hold's call or a bank statement changes it, and a person watching it is waiting for exactly that. */
const EVERY_MINUTE = 60_000;

/** The control is the tenant's, so the cache key names who is asking. */
export function useOverview(enabled: boolean) {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return useQuery({ queryKey: [OVERVIEW_KEY, tenant, principal], queryFn: getOverview, enabled, refetchInterval: EVERY_MINUTE });
}
