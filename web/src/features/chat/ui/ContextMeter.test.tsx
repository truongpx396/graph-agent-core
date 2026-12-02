import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "@/app/queryClient";
import { wire } from "@/app/wiring";
import type { ContextUsage } from "@/shared/api";
import { fakeApi, json } from "@/test/fakeApi";
import { useChat } from "../model/store";
import { ContextMeter } from "./ContextMeter";

const usage = (over: Partial<ContextUsage> = {}): ContextUsage => ({
  window_tokens: 300_000, compact_at_tokens: 250_000, used_tokens: 36_900, system_prompt_tokens: 1_500, tools_tokens: 3_400,
  message_tokens: 20_000, tool_result_tokens: 10_000, skill_tokens: 2_000, retrieved_tokens: 0, summary_tokens: 0,
  conversation_usage: { tokens: 102_672, cost_usd: 0.0389, model_calls: 26 },
  last_model_call: { input_tokens: 2_000, cached_input_tokens: 1_300, at: "2026-12-03T09:00:00Z" }, ...over,
});

const ROUTE = "GET /chat/sessions/t1/context";
let unwire = () => {};

function show() {
  const queryClient = createQueryClient();
  unwire = wire(queryClient);
  return render(
    <QueryClientProvider client={queryClient}>
      <ContextMeter />
    </QueryClientProvider>,
  );
}

// Only the clock and its interval are faked: the query and the rendering wait on real timers.
const at = (iso: string) => vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"], now: Date.parse(iso) });

const row = (name: string) => within(screen.getByRole("dialog", { name: "Context" })).getByRole("row", { name: new RegExp(`^${name}`) }).textContent;

describe("the context meter", () => {
  beforeEach(() => useChat.setState({ threadId: "t1", historyThreadId: "t1", entries: [], turn: null }));
  afterEach(() => {
    unwire();
    useChat.getState().startFresh();
    vi.unstubAllGlobals();
  });

  it("shows how much of the window is used, and the parts of it after a click", async () => {
    fakeApi({ [ROUTE]: () => json(usage()) });
    show();

    await userEvent.click(await screen.findByRole("button", { name: "Context used: 12%" }));

    expect(row("System prompt")).toBe("System prompt1.5k<1%");
    expect(row("Tools")).toBe("Tools3.4k1%");
    expect(row("Messages")).toBe("Messages20k7%");
    expect(row("Skills")).toBe("Skills2k<1%");
    expect(row("Free space")).toBe("Free space263.1k88%");
    expect(screen.getByRole("dialog").textContent).toContain("History is 32k of 250k.");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says what the conversation has used, apart from the size", async () => {
    fakeApi({ [ROUTE]: () => json(usage()) });
    show();

    await userEvent.click(await screen.findByRole("button", { name: "Context used: 12%" }));

    expect(screen.getByRole("dialog").textContent).toContain("Used by this conversation102.7k tokens · $0.04 · 26 model calls");
  });

  it("says unknown when the total cannot be read, and shows the breakdown still", async () => {
    fakeApi({ [ROUTE]: () => json(usage({ conversation_usage: null })) });
    show();

    await userEvent.click(await screen.findByRole("button", { name: /Context used/ }));

    expect(screen.getByRole("dialog").textContent).toContain("Used by this conversationunknown");
    expect(row("Tools")).toBe("Tools3.4k1%");
  });

  it("says a part no model call has recorded is unknown, not zero", async () => {
    fakeApi({ [ROUTE]: () => json(usage({ system_prompt_tokens: null, tools_tokens: null })) });
    show();

    await userEvent.click(await screen.findByRole("button", { name: /Context used/ }));

    expect(row("System prompt")).toBe("System promptunknown");
  });

  it("asks nothing about a conversation that has not begun", () => {
    useChat.getState().startFresh();
    const api = fakeApi({});
    const { container } = show();

    expect(container.textContent).toBe("");
    expect(api.calls).toEqual([]);
  });

  describe("what the provider's cache served of the latest call", () => {
    afterEach(() => vi.useRealTimers());

    it("is said beside the ring, with how long ago the call finished", async () => {
      at("2026-12-03T09:00:40Z");
      fakeApi({ [ROUTE]: () => json(usage()) });
      show();

      const hint = await screen.findByText("65% cached · 40 s ago");

      expect(hint.id).toBe("contextCache");
      expect(hint.nextElementSibling?.id).toBe("contextMeter");
    });

    it("keeps being true: the time since moves on without a new read", async () => {
      at("2026-12-03T09:00:40Z");
      const api = fakeApi({ [ROUTE]: () => json(usage()) });
      show();
      await screen.findByText("65% cached · 40 s ago");

      act(() => {
        vi.advanceTimersByTime(80_000);
      });

      expect(screen.getByText("65% cached · 2 min ago")).toBeTruthy();
      expect(api.sent(ROUTE).length).toBe(1);
    });

    it("says nothing before the conversation has had a call, or when the call cannot be read", async () => {
      at("2026-12-03T09:00:40Z");
      fakeApi({ [ROUTE]: () => json(usage({ last_model_call: null })) });
      show();

      await screen.findByRole("button", { name: /Context used/ });

      expect(screen.queryByText(/cached/)).toBeNull();
    });
  });

  it("reads again once a turn settles", async () => {
    let used = 3_000;
    const api = fakeApi({ [ROUTE]: () => json(usage({ used_tokens: used })) });
    show();
    await screen.findByRole("button", { name: "Context used: 1%" });

    used = 150_000;
    act(() => useChat.setState({ turn: { id: "turn", entryId: "e", phase: "streaming", since: 0, abort: new AbortController(), unconfirmed: null } }));
    act(() => useChat.setState({ turn: null }));

    expect(await screen.findByRole("button", { name: "Context used: 50%" })).toBeTruthy();
    expect(api.sent(ROUTE).length).toBe(2);
  });
});
