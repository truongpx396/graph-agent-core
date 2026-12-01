// Usage in the words a turn's footer and the context panel show. Unknown is said to be unknown, never shown as zero.
import type { Usage } from "./entry";

export function tokensText(tokens: number | null): string {
  if (tokens === null) return "tokens unknown";
  return tokens < 1000 ? `${tokens} tokens` : `${(tokens / 1000).toFixed(1)}k tokens`;
}

export function costText(cost: number | null): string {
  if (cost === null) return "cost unknown";
  if (cost === 0) return "$0";
  if (cost < 0.0001) return "under $0.0001";
  return `$${cost < 0.01 ? cost.toPrecision(2) : cost.toFixed(2)}`;
}

/** The server's tier names, in words. `local` is the router's name for the default model, which need not be local. A name not listed is not shown. */
const TIERS = new Map([["local", "default tier"], ["medium", "medium tier"], ["strong", "strong tier"]]);

/** `model · tier · tokens · cost`. A turn no model answered (a cached answer, a refused message) says so. */
export function usageText(usage: Usage): string {
  if (usage.calls === 0) return "no model call";
  const model = usage.model?.split("/").at(-1) ?? "model unknown";
  return [model, TIERS.get(usage.route ?? ""), tokensText(usage.tokens), costText(usage.costUsd)].filter(Boolean).join(" · ");
}
