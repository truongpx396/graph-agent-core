// Following a turn this page did not start (RUNTIME_PATTERNS.md 165): a system run, a teammate's message, an answer given from Slack.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useHintLink } from "@/shared/api";
import { fakeApi, json, openStream, sse } from "@/test/fakeApi";
import { liveDelay, useLiveTurn } from "./live";
import { useChat } from "./store";

const paused = { tool_calls: [{ name: "create_ticket", args: {} }], resumable: true, approval_id: "apr_1", items: [] };

describe("watching a turn", () => {
  it("ends a pause someone answered elsewhere, and shows what ran after it", async () => {
    fakeApi({ "GET /chat/stream/r-2": () => sse({ type: "token", content: "Ticket 12 opened." }, { type: "done" }) });
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    useChat.getState().restorePendingApproval("t-team", paused);
    expect(useChat.getState().turn?.phase).toBe("paused");

    useChat.getState().watch("t-team", "r-2");

    await vi.waitFor(() => expect(useChat.getState().turn).toBeNull());
    const [pause, outcome] = useChat.getState().entries;
    expect(pause).toMatchObject({ kind: "assistant", approval: null, done: true });
    expect(outcome).toMatchObject({ kind: "assistant", answer: "Ticket 12 opened.", done: true });
  });

  it("reads nothing while a turn of this page's own is streaming, nor for a conversation no longer open", async () => {
    const stream = openStream();
    const api = fakeApi({ "POST /chat/stream/queued": () => stream.response });
    useChat.getState().open("t-mine");
    void useChat.getState().send("hello");
    await vi.waitFor(() => expect(useChat.getState().turn?.phase).toBe("streaming"));

    useChat.getState().watch("t-mine", "r-other");
    useChat.getState().watch("t-elsewhere", "r-other");

    expect(api.sent("GET /chat/stream/r-other")).toEqual([]);
    stream.send({ type: "done" });
    stream.close();
  });
});

const live = (turn: object | null) => ({ "GET /chat/sessions/t-team/live": () => json(turn) });
/** One client for the whole test: a wrapper that built its own on each render would lose the cache. */
const withClient = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
};
const asks = (api: ReturnType<typeof fakeApi>) => api.sent("GET /chat/sessions/t-team/live").length;
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

// How often a conversation where nothing starts is asked. It was every 5 s for as long as the page was open, a flood of "null" in the network log.
describe("asking whether a turn started", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("waits longer after each answer that names no turn, up to a minute", () => {
    expect([1, 2, 3, 4, 5, 6, 40].map(liveDelay)).toEqual([5_000, 10_000, 20_000, 40_000, 60_000, 60_000, 60_000]);
  });

  it("asks after 5, 10, 20 and 40 seconds, then once a minute, while nothing starts", async () => {
    const api = fakeApi(live(null));
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    expect(asks(api)).toBe(1);

    let count = 1;
    for (const gap of [5_000, 10_000, 20_000, 40_000, 60_000, 60_000]) {
      await wait(gap - 1);
      expect(asks(api)).toBe(count); // not before its time
      await wait(1);
      expect(asks(api)).toBe(++count);
    }
  });

  it("starts again at the short wait when the person comes back to the tab", async () => {
    const api = fakeApi(live(null));
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    for (const gap of [5_000, 10_000, 20_000, 40_000]) await wait(gap);
    expect(asks(api)).toBe(5); // now at the longest wait

    document.dispatchEvent(new Event("visibilitychange"));
    await wait(60_000);
    expect(asks(api)).toBe(6);
    await wait(5_000); // the next ask is 5 s away, not 60: the reset happened before the answer that counts it
    expect(asks(api)).toBe(7);
  });

  it("starts again at the short wait in another conversation", async () => {
    const api = fakeApi({ ...live(null), "GET /chat/sessions/t-other/live": () => json(null) });
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    for (const gap of [5_000, 10_000, 20_000, 40_000]) await wait(gap);

    act(() => useChat.getState().open("t-other", { canSend: false, canApprove: false }));
    await wait(0);
    expect(api.sent("GET /chat/sessions/t-other/live").length).toBe(1);
    await wait(5_000);
    expect(api.sent("GET /chat/sessions/t-other/live").length).toBe(2);
  });

  it("follows a turn the first time an ask names one, however long it had been quiet", async () => {
    let turn: object | null = null;
    const api = fakeApi({
      "GET /chat/sessions/t-team/live": () => json(turn),
      "GET /chat/stream/r-9": () => sse({ type: "token", content: "Opened." }, { type: "done" }),
    });
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    for (const gap of [5_000, 10_000, 20_000, 40_000]) await wait(gap);
    expect(api.sent("GET /chat/stream/r-9")).toEqual([]);

    turn = { request_id: "r-9" };
    await wait(60_000);
    await wait(100); // the ask is answered, then the stream is read

    expect(api.sent("GET /chat/stream/r-9")).toHaveLength(1);
    expect(useChat.getState().entries.at(-1)).toMatchObject({ kind: "assistant", answer: "Opened." });
  });
});

// While the server's hint stream is up it says when a turn starts (specs/035), and the ask is only the net for a hint that was lost.
describe("asking behind the hint stream", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("asks once when the conversation opens, then only every five minutes, while the stream is up", async () => {
    useHintLink.setState({ link: "up" });
    const api = fakeApi(live(null));
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    expect(asks(api)).toBe(1);

    await wait(299_999);
    expect(asks(api)).toBe(1);
    await wait(1);
    expect(asks(api)).toBe(2);
    await wait(300_000);
    expect(asks(api)).toBe(3);
  });

  it("goes back to the short waits as soon as the stream is down, without waiting out the five minutes", async () => {
    useHintLink.setState({ link: "up" });
    const api = fakeApi(live(null));
    useChat.getState().open("t-team", { canSend: false, canApprove: false });
    renderHook(() => useLiveTurn(true), { wrapper: withClient() });
    await wait(0);
    await wait(60_000);
    expect(asks(api)).toBe(1);

    act(() => useHintLink.setState({ link: "down" }));
    await wait(5_000);
    expect(asks(api)).toBe(2);
  });
});
