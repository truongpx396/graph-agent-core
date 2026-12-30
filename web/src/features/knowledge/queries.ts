import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { listUnanswered, settleUnanswered } from "./api";

const KEY = "unanswered-questions";

/** The list is the tenant's and only some people's, so the cache key names who is asking. Read once for the navigation, and again when the page opens. */
export function useUnanswered(enabled: boolean) {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return useQuery({ queryKey: [KEY, tenant, principal], queryFn: listUnanswered, enabled });
}

/** Takes a question off the list, or puts it back. The list is read again either way: the server merges the wordings, so it knows what is left. */
export function useSettle() {
  const client = useQueryClient();
  return useMutation({ mutationFn: settleUnanswered, onSuccess: () => client.invalidateQueries({ queryKey: [KEY] }) });
}
