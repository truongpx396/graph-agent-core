// Following a turn this page did not start (RUNTIME_PATTERNS.md 165): a system run, a teammate's message, an answer given from Slack.
import { describe, expect, it, vi } from "vitest";
import { fakeApi, openStream, sse } from "@/test/fakeApi";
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
