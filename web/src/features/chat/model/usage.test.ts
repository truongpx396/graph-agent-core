import { describe, expect, it } from "vitest";
import type { Usage } from "./entry";
import { costText, tokensText, usageText } from "./usage";

const usage = (over: Partial<Usage> = {}): Usage => ({ model: "gemini/gemini-3.5-flash-lite", route: "local", tokens: 2042, costUsd: 0.0021, calls: 2, ...over });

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
