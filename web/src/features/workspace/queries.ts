import { useQuery } from "@tanstack/react-query";
import { readRuntime } from "./api";
import { useWorkspace } from "./store";

/** The runtime card. It describes the deployment, so it is read once per caller. */
export function useRuntime(enabled: boolean) {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return useQuery({ queryKey: ["runtime", tenant, principal], queryFn: readRuntime, enabled, staleTime: Number.POSITIVE_INFINITY });
}
