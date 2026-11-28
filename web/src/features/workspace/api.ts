import { apiJson, type RuntimeCard } from "@/shared/api";

/** What this deployment offers: the domains, so the page hardcodes none (specs/025). */
export const readRuntime = () => apiJson<RuntimeCard>("/v1/runtime");
