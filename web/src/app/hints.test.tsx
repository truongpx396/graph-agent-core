// What the page does with a hint (specs/035): ask, as itself, the question its poll would have asked, sooner.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CONTEXT_KEY, LIVE_KEY, STEPS_KEY, useChat, useLiveTurn } from "@/features/chat";
import { APPROVALS_KEY, NOTICES_KEY, SESSIONS_KEY } from "@/features/sessions";
import { useWorkspace } from "@/features/workspace";
import { type Hint, useHintLink } from "@/shared/api";
import { fakeApi, json, openStream, sse } from "@/test/fakeApi";
import { onHint, useTurnHints } from "./hints";

const hello = { type: "hello", max_age_seconds: 600, keepalive_seconds: 20 };
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const keysOf = (spy: { mock: { calls: unknown[][] } }) => spy.mock.calls.map(([filters]) => (filters as { queryKey: unknown[] }).queryKey);

beforeEach(() => vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

/** The keys a hint invalidates, in order. The spy is made per test: the config restores every mock after each one. */
function invalidated(hint: Hint): unknown[][] {
  const client = new QueryClient();
  const spy = vi.spyOn(client, "invalidateQueries");
  onHint(client, hint);
  return keysOf(spy);
}

describe("what a hint refetches", () => {
  it("a start: the open conversation's live read at once, and the list (a run a pipeline started is new there)", () => {
    expect(invalidated({ kind: "started", threadId: "t-1", domain: "ops" })).toEqual([[LIVE_KEY, "t-1"], [SESSIONS_KEY]]);
  });

  it("an end: what a turn that settled changes, which is what this page refetches for a turn of its own", () => {
    expect(invalidated({ kind: "settled", threadId: "t-1", domain: "ops" })).toEqual([[SESSIONS_KEY], [APPROVALS_KEY], [NOTICES_KEY], [CONTEXT_KEY], [STEPS_KEY]]);
  });

  it("a resync: all of it, live reads included, because hints may have been lost and a turn may have started", () => {
    expect(invalidated({ kind: "resync", threadId: "", domain: "" })).toEqual([[SESSIONS_KEY], [APPROVALS_KEY], [NOTICES_KEY], [CONTEXT_KEY], [STEPS_KEY], [LIVE_KEY]]);
  });
});

const withClient = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
};

describe("the stream and the live read together", () => {
  it("shows a turn the moment it starts, not at the slow poll that stays behind the stream", async () => {
    const stream = openStream();
    let turn: object | null = null;
    const api = fakeApi({
      "GET /chat/events": () => stream.response,
      // The server names a running turn until it ends; once is all this test needs.
      "GET /chat/sessions/t-team/live": () => {
        const named = turn;
        turn = null;
        return json(named);
      },
      "GET /chat/stream/r-1": () => sse({ type: "token", content: "On it." }, { type: "done" }),
    });
    const live = () => api.sent("GET /chat/sessions/t-team/live").length;
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(
      () => {
        useTurnHints(true);
        useLiveTurn(true);
      },
      { wrapper: withClient() },
    );
    await wait(0);
    expect(live()).toBe(1); // asked when the conversation opened, and nothing was running

    stream.send(hello);
    await wait(100);
    expect(useHintLink.getState().link).toBe("up");
    expect(live()).toBe(2); // hello: the gap before it is unknown, so it asks again

    turn = { request_id: "r-1" };
    stream.send({ type: "hint", kind: "started", thread_id: "t-team", domain: "ops" });
    await wait(100); // not a minute, and not five: a hundred milliseconds
    expect(live()).toBeGreaterThanOrEqual(3); // (one more once the followed turn ends: the page asks again when it is quiet)
    expect(api.sent("GET /chat/stream/r-1")).toHaveLength(1);
    expect(useChat.getState().entries.at(-1)).toMatchObject({ kind: "assistant", answer: "On it." });
  });

  it("a start in a conversation that is not open asks nothing about the one that is", async () => {
    const stream = openStream();
    const api = fakeApi({ "GET /chat/events": () => stream.response, "GET /chat/sessions/t-team/live": () => json(null) });
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(
      () => {
        useTurnHints(true);
        useLiveTurn(true);
      },
      { wrapper: withClient() },
    );
    stream.send(hello);
    await wait(100);
    const before = api.sent("GET /chat/sessions/t-team/live").length;

    stream.send({ type: "hint", kind: "started", thread_id: "t-elsewhere", domain: "ops" });
    await wait(100);
    expect(api.sent("GET /chat/sessions/t-team/live")).toHaveLength(before);
    expect(api.sent("GET /chat/sessions/t-elsewhere/live")).toEqual([]);
  });
});

const hook = (enabled: boolean) => renderHook(({ on }) => useTurnHints(on), { initialProps: { on: enabled }, wrapper: withClient() });

describe("whose stream it is", () => {
  it("opens none while signed out, and none again after signing out", async () => {
    const api = fakeApi({ "GET /chat/events": () => openStream().response });
    const view = hook(false);
    await wait(0);
    expect(api.sent("GET /chat/events")).toEqual([]);

    view.rerender({ on: true });
    await wait(0);
    expect(api.sent("GET /chat/events")).toHaveLength(1);

    view.rerender({ on: false });
    expect(useHintLink.getState().link).toBe("off");
  });

  it("opens a new one for a different person, because the server reads who they are only when it connects", async () => {
    const api = fakeApi({ "GET /chat/events": () => openStream().response });
    hook(true);
    await wait(0);
    expect(api.sent("GET /chat/events")).toHaveLength(1);

    act(() => useWorkspace.setState({ principal: "someone-else" }));
    await wait(0);
    expect(api.sent("GET /chat/events")).toHaveLength(2);
  });
});
