import { describe, expect, it } from "vitest";
import type { Usage } from "./entry";
import { agoText, cacheText, costText, tokensText, usageText } from "./usage";

const usage = (over: Partial<Usage> = {}): Usage => ({ model: "gemini/gemini-3.5-flash-lite", route: "local", tokens: 2042, cachedTokens: 0, costUsd: 0.0021, calls: 2, ...over });

describe("what a turn used", () => {
  it("is one line: model, tier, tokens, cost", () => {
    expect(usageText(usage())).toBe("gemini-3.5-flash-lite · default tier · 2.0k tokens · $0.0021");
  });

  // "local" beside a hosted model's name read as "this ran on my machine".
  it.each([["local", "default tier"], ["medium", "medium tier"], ["strong", "strong tier"]])("says the %s route as %s", (route, words) => {
    expect(usageText(usage({ route }))).toContain(` · ${words} · `);
  });

  it.each(["huge", "constructor"])("leaves out a tier name it does not know (%s)", (route) => {
    expect(usageText(usage({ route }))).toBe("gemini-3.5-flash-lite · 2.0k tokens · $0.0021");
  });

  it("says how much of the input the provider's cache served, as part of the tokens", () => {
    expect(usageText(usage({ tokens: 6495, cachedTokens: 4005 }))).toBe("gemini-3.5-flash-lite · default tier · 6.5k tokens (4.0k cached) · $0.0021");
    expect(usageText(usage({ tokens: 900, cachedTokens: 512 }))).toContain(" · 900 tokens (512 cached) · ");
  });

  it.each([[0], [null]])("says nothing of the cache when there was none to say (%s)", (cachedTokens) => {
    expect(usageText(usage({ cachedTokens }))).toBe("gemini-3.5-flash-lite · default tier · 2.0k tokens · $0.0021");
  });

  it("says unknown for what is unknown, never zero", () => {
    expect(usageText(usage({ tokens: null, costUsd: null, model: null, route: null }))).toBe("model unknown · tokens unknown · cost unknown");
  });

  it("says when no model was called at all", () => {
    expect(usageText(usage({ calls: 0, model: null, route: null, tokens: 0, costUsd: 0 }))).toBe("no model call");
  });

  it.each([[0, "$0"], [0.00000001, "under $0.0001"], [0.0021, "$0.0021"], [1.5, "$1.50"]])("writes %s dollars as %s", (cost, text) => {
    expect(costText(cost)).toBe(text);
  });

  it("writes small counts whole", () => {
    expect(tokensText(999)).toBe("999 tokens");
  });
});

describe("how long ago", () => {
  it.each([
    [-3_000, "just now"], [0, "just now"], [4_900, "just now"], [5_000, "5 s ago"], [43_000, "40 s ago"], [59_999, "55 s ago"],
    [60_000, "1 min ago"], [125_000, "2 min ago"], [3_599_000, "59 min ago"], [3_600_000, "1 h ago"], [86_400_000, "1 d ago"],
  ])("writes %s ms as %s", (ms, text) => {
    expect(agoText(ms)).toBe(text);
  });
});

const NOW = Date.parse("2026-12-03T09:00:40Z");
const call = (cached: number, input = 2000, at = "2026-12-03T09:00:00Z") => ({ input_tokens: input, cached_input_tokens: cached, at });

describe("what the latest call read from the provider's cache", () => {
  it("is the share and the time since, in one phrase", () => {
    expect(cacheText(call(1300), NOW)).toBe("65% cached · 40 s ago");
  });

  it("says 0% when the provider served nothing from cache, and a call it all came from is 100%", () => {
    expect(cacheText(call(0), NOW)).toBe("0% cached · 40 s ago");
    expect(cacheText(call(2000), NOW)).toBe("100% cached · 40 s ago");
  });

  it("never shows something cached as 0%", () => {
    expect(cacheText(call(5, 2000), NOW)).toBe("<1% cached · 40 s ago");
  });

  it.each([[call(10, 0)], [call(0, 2000, "not a time")]])("says nothing it cannot work out (%#)", (broken) => {
    expect(cacheText(broken, NOW)).toBeNull();
  });
});
