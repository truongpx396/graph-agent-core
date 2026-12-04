import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { createConnector, deleteConnector, listConnectors, testConnector, updateConnector } from "./api";

export const CONNECTORS_KEY = "connectors";

/** The tenant's connectors are the tenant's, so the cache key names who is asking. */
function useScope() {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return [tenant, principal] as const;
}

export function useConnectors(enabled: boolean) {
  const scope = useScope();
  return useQuery({ queryKey: [CONNECTORS_KEY, ...scope], queryFn: listConnectors, enabled });
}

/** Every change rereads the list: the server is the one that knows the hint, the order and whether the caller may still edit. */
export function useConnectorActions() {
  const client = useQueryClient();
  const scope = useScope();
  const reread = () => client.invalidateQueries({ queryKey: [CONNECTORS_KEY, ...scope] });
  return {
    create: useMutation({ mutationFn: createConnector, onSuccess: reread }),
    update: useMutation({ mutationFn: ({ id, ...change }: { id: string } & Parameters<typeof updateConnector>[1]) => updateConnector(id, change), onSuccess: reread }),
    remove: useMutation({ mutationFn: deleteConnector, onSuccess: reread }),
    test: useMutation({ mutationFn: testConnector }),
  };
}
