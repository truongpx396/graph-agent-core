// Usage in the words a turn's footer and the context panel show. Unknown is said to be unknown, never shown as zero.
import type { UsageEvent } from "@/shared/api";
import type { Usage } from "./entry";

/** A turn's `usage` event, live or kept with the answer in the transcript, as the footer reads it. */
export function usageFrom(event: UsageEvent): Usage {
  const { input_tokens: input, output_tokens: output } = event;
  return {
    model: event.model,
    route: event.route,
    tokens: input === null || output === null ? null : input + output,
    cachedTokens: event.cached_input_tokens,
    costUsd: event.cost_usd,
    calls: event.model_calls,
  };
}

const compact = (tokens: number) => (tokens < 1000 ? `${tokens}` : `${(tokens / 1000).toFixed(1)}k`);

export function tokensText(tokens: number | null): string {
  return tokens === null ? "tokens unknown" : `${compact(tokens)} tokens`;
}

export function costText(cost: number | null): string {
  if (cost === null) return "cost unknown";
  if (cost === 0) return "$0";
  if (cost < 0.0001) return "under $0.0001";
  return `$${cost < 0.01 ? cost.toPrecision(2) : cost.toFixed(2)}`;
}

/** The server's tier names, in words. `local` is the router's name for the default model, which need not be local. A name not listed is not shown. */
const TIERS = new Map([["local", "default tier"], ["medium", "medium tier"], ["strong", "strong tier"]]);

/** `model · tier · tokens (n cached) · cost`. A turn no model answered (a cached answer, a refused message) says so. Cached tokens are part of the tokens, and
 * are said only when there were some: a provider that reports no cache reads looks the same as a turn that had none, and neither has anything to show. */
export function usageText(usage: Usage): string {
  if (usage.calls === 0) return "no model call";
  const model = usage.model?.split("/").at(-1) ?? "model unknown";
  const tokens = usage.cachedTokens ? `${tokensText(usage.tokens)} (${compact(usage.cachedTokens)} cached)` : tokensText(usage.tokens);
  return [model, TIERS.get(usage.route ?? ""), tokens, costText(usage.costUsd)].filter(Boolean).join(" · ");
}

/** How long ago, in the words the meter uses. A call that finished a moment "in the future" (this clock behind the server's) is just now. */
export function agoText(ms: number): string {
  const seconds = Math.floor(Math.max(ms, 0) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${Math.floor(seconds / 5) * 5} s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.floor(hours / 24)} d ago`;
}

export interface LastCall {
  input_tokens: number;
  cached_input_tokens: number;
  at: string;
}

/** `65% cached · 40 s ago`: how much of the latest answer-writing call's input the provider served from its prompt cache, and when it finished. What
 * happened, not a promise about the next call: the provider states no time for which a cache is kept. Something cached is never shown as 0%. */
export function cacheText(call: LastCall, now: number): string | null {
  const finished = Date.parse(call.at);
  if (call.input_tokens <= 0 || Number.isNaN(finished)) return null;
  const share = (call.cached_input_tokens / call.input_tokens) * 100;
  const percent = share > 0 && share < 1 ? "<1%" : `${Math.round(share)}%`;
  return `${percent} cached · ${agoText(now - finished)}`;
}
