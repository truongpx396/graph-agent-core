// The facts a conversation suggests remembering, as the person sees and answers them, against a fake API.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useChat } from "@/features/chat";
import { fakeApi, json } from "@/test/fakeApi";
import { MemorySuggestions, useMemorySuggestions } from ".";
import { PAUSE_MS } from "./queries";

const EUR = { id: "s1", fact: "Prefers prices in EUR", said: "always give me prices in EUR" };
const HANOI = { id: "s2", fact: "Works in the Hanoi office", said: "I work in the Hanoi office" };
const LIST = "/chat/sessions/t1/memory-suggestions";

function Page({ on = true }: { on?: boolean }) {
  const suggestions = useMemorySuggestions(on);
  return suggestions.length > 0 ? <MemorySuggestions suggestions={suggestions} /> : <p>nothing</p>;
}

function show(routes: Parameters<typeof fakeApi>[0], on = true) {
  const api = fakeApi(routes);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = () => (
    <QueryClientProvider client={client}>
      <Page on={on} />
    </QueryClientProvider>
  );
  return { api, page, ...render(page()) };
}
const turn = (running: boolean) => act(() => useChat.setState({ turn: running ? ({ phase: "streaming" } as never) : null }));

beforeEach(() => useChat.setState({ threadId: "t1", historyThreadId: "t1", access: null, turn: null, entries: [] }));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("facts worth remembering", () => {
  it("shows what would be saved and the person's own words, and saves only on Remember", async () => {
    const { api } = show({ [`GET ${LIST}`]: () => json({ suggestions: [EUR, HANOI] }), [`POST ${LIST}/s1`]: () => new Response(null, { status: 204 }) });
    const user = userEvent.setup();
    expect(await screen.findByText(EUR.fact)).toBeTruthy();
    expect(screen.getByText(`You said: “${EUR.said}”`)).toBeTruthy();
    expect(api.calls.filter((call) => call.method === "POST")).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: `Remember: ${EUR.fact}` }));
    await user.click(await screen.findByRole("button", { name: `Forget: ${EUR.fact}` }));

    await waitFor(() => expect(screen.queryByText(EUR.fact)).toBeNull());
    expect(screen.getByText(HANOI.fact)).toBeTruthy();
    expect(api.calls.filter((call) => call.method === "POST").map((call) => call.body)).toEqual([{ remember: true }, { remember: false }]);
  });

  it("keeps the question when the answer could not be saved", async () => {
    show({ [`GET ${LIST}`]: () => json({ suggestions: [EUR] }), [`POST ${LIST}/s1`]: () => json({ detail: "no" }, 500) });
    await userEvent.setup().click(await screen.findByRole("button", { name: `Remember: ${EUR.fact}` }));
    expect(await screen.findByText(/Couldn't save this/)).toBeTruthy();
    expect(screen.getByRole("button", { name: `Remember: ${EUR.fact}` })).toBeTruthy();
  });

  it("asks once the person has paused after a turn, not while they keep writing", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { api } = show({ [`GET ${LIST}`]: () => json({ suggestions: [] }), [`POST ${LIST}`]: () => json({ suggestions: [EUR] }) });
    const looks = () => api.calls.filter((call) => call.method === "POST").length;
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS * 2));
    expect(looks()).toBe(0); // opened, nothing written

    turn(true);
    turn(false);
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS / 2));
    turn(true);
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS * 2));
    expect(looks()).toBe(0);

    turn(false);
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS + 100));
    expect(looks()).toBe(1);
    expect(screen.getByText(EUR.fact)).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS * 2));
    expect(looks()).toBe(1);
  });

  it("asks nothing where it is off, nor in a teammate's conversation", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const off = show({}, false);
    turn(true);
    turn(false);
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS * 2));
    expect(off.api.calls).toHaveLength(0);
    off.unmount();

    act(() => useChat.setState({ access: { canSend: true, canApprove: false } }));
    const team = show({});
    turn(true);
    turn(false);
    await act(() => vi.advanceTimersByTimeAsync(PAUSE_MS * 2));
    expect(team.api.calls).toHaveLength(0);
  });
});
