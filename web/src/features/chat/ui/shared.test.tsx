// A conversation the team shares (specs/031): what the page says a reader or an approver may do. The server decides; this proves the words and the missing buttons.
import { QueryClientProvider } from "@tanstack/react-query";
import { render as mount, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "@/app/queryClient";
import { fakeApi } from "@/test/fakeApi";
import { assistantEntry, replayedEntry } from "../model/entry";
import { useChat } from "../model/store";
import { Composer } from "./Composer";

// The composer carries the context meter, which asks the server; nothing is listed, so it reads a 404 and stays quiet.
const render = (ui: React.ReactElement) => mount(<QueryClientProvider client={createQueryClient()}>{ui}</QueryClientProvider>);

beforeEach(() => void fakeApi({}));
afterEach(() => {
  useChat.getState().startFresh();
  vi.unstubAllGlobals();
});

describe("a conversation the team shares", () => {
  it("is read-only for a reader: no message box, and it says who can continue it", () => {
    useChat.getState().open("team-1", { canSend: false, canApprove: false });
    const { container } = render(<Composer domainName="Inbox" />);
    expect(screen.getByRole("status").textContent).toContain("Only the team's approvers can continue it");
    expect(container.querySelector("#input")).toBeNull();
    expect(container.querySelector("#send")).toBeNull();
  });

  it("lets a reader write when the operator allows it, but never tells them to answer a request they cannot see", () => {
    useChat.getState().open("team-1", { canSend: true, canApprove: false });
    useChat.setState({ entries: [assistantEntry("a1", { approval: { id: "x", calls: [], items: [], approvableBy: null } })], turn: { id: "t", entryId: "a1", phase: "paused", since: 0, abort: new AbortController() } as never });
    const { container } = render(<Composer domainName="Inbox" />);
    expect(container.querySelector("#input")).not.toBeNull();
    expect(container.querySelector("#stop")).toBeNull();
    expect(container.textContent).toContain("waiting for an approver");
    expect(container.textContent).not.toContain("Answer the request above");
  });

  it("tells an approver whose answer a request on somebody's own account needs, and leaves them the way to stop it", () => {
    useChat.getState().open("team-1", { canSend: true, canApprove: true });
    const approval = { id: "x", calls: [], items: [], approvableBy: { accounts: ["lan@example.com"], you: false } };
    useChat.setState({ entries: [assistantEntry("a1", { approval })], turn: { id: "t", entryId: "a1", phase: "paused", since: 0, abort: new AbortController() } as never });
    const { container } = render(<Composer domainName="Inbox" />);
    expect(container.textContent).toContain("waiting for the owner of lan@example.com");
    expect(container.textContent).not.toContain("Answer the request above");
    expect(container.querySelector("#stop")).not.toBeNull();
  });

  it("is the person's own, in full, when the list did not say it was the team's", () => {
    useChat.getState().open("mine-1");
    const { container } = render(<Composer domainName="Inbox" />);
    expect(container.querySelector("#input")).not.toBeNull();
    expect(useChat.getState().access).toBeNull();
  });

  it("forgets the team's rule when the person starts a new conversation", () => {
    useChat.getState().open("team-1", { canSend: false, canApprove: false });
    useChat.getState().startFresh();
    expect(useChat.getState().access).toBeNull();
  });

  it("shows who wrote a message when the server says", () => {
    expect(replayedEntry({ index: 0, role: "user", text: "any news?", author: "Bob (bob)" })).toMatchObject({ kind: "user", author: "Bob (bob)" });
    expect(replayedEntry({ index: 1, role: "user", text: "mine" })).not.toHaveProperty("author");
  });
});
