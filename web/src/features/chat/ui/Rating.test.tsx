// Thumbs on an answer: what is sent, what stays pressed, and what happens when it cannot be saved.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { assistantEntry, replayedEntry } from "../model/entry";
import { applyEvent } from "../model/reducer";
import { AssistantMessage } from "./AssistantMessage";
import { Rating } from "./Rating";

const nothing = () => undefined;
const accepted = () => new Response(null, { status: 204 });
const thumb = (name: "Good answer" | "Bad answer") => screen.getByRole("button", { name });
const pressed = () => ["Good answer", "Bad answer"].map((name) => thumb(name as "Good answer").getAttribute("aria-pressed"));
const rate = (initial: "up" | "down" | null = null) => render(<Rating threadId="t1" messageId="a1" initial={initial} />);

afterEach(() => void vi.unstubAllGlobals());

describe("rating an answer", () => {
  it("sends the answer's id and shows the thumb as pressed", async () => {
    const api = fakeApi({ "POST /chat/feedback": accepted });
    rate();
    await userEvent.click(thumb("Good answer"));
    await screen.findByText("Saved");
    expect(api.sent("POST /chat/feedback").map((call) => call.body)).toEqual([{ thread_id: "t1", message_id: "a1", rating: "up" }]);
    expect(pressed()).toEqual(["true", "false"]);
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("offers a comment on thumbs down and sends it with the rating", async () => {
    const api = fakeApi({ "POST /chat/feedback": accepted });
    rate();
    await userEvent.click(thumb("Bad answer"));
    await userEvent.type(screen.getByRole("textbox", { name: "What was wrong with this answer?" }), "  wrong window  ");
    await userEvent.click(screen.getByRole("button", { name: "Send comment" }));
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
    expect(api.sent("POST /chat/feedback").map((call) => call.body)).toEqual([
      { thread_id: "t1", message_id: "a1", rating: "down" },
      { thread_id: "t1", message_id: "a1", rating: "down", comment: "wrong window" },
    ]);
    expect(pressed()).toEqual(["false", "true"]);
  });

  it("sends nothing when the chosen thumb is pressed again, so an earlier comment is not wiped", async () => {
    const api = fakeApi({ "POST /chat/feedback": accepted });
    rate("down");
    await userEvent.click(thumb("Bad answer"));
    expect(screen.getByRole("textbox")).toBeTruthy();
    expect(api.calls).toEqual([]);
  });

  it.each([
    ["refused", () => json({ detail: "session not found" }, 404)],
    ["not sent", () => Promise.reject(new TypeError("offline"))],
  ])("goes back to what it was when the rating is %s", async (_, answer) => {
    fakeApi({ "POST /chat/feedback": answer });
    rate("up");
    await userEvent.click(thumb("Bad answer"));
    await screen.findByText("Couldn't save your rating. Try again.");
    expect(pressed()).toEqual(["true", "false"]);
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});

const show = (entry: ReturnType<typeof assistantEntry>) => render(<AssistantMessage entry={entry} onAsk={nothing} threadId="t1" />);

describe("which messages can be rated", () => {
  it("is a live answer once the server has named it", () => {
    const streaming = assistantEntry("e1", { draft: "Thirty days." });
    expect(show(streaming).queryByRole("button", { name: "Good answer" })).toBeNull();
    const done = applyEvent(streaming, { type: "done", message_id: "a1" });
    expect(done.messageId).toBe("a1");
    expect(show(done).getByRole("button", { name: "Good answer" })).toBeTruthy();
  });

  it("is a replayed answer, with the rating given before", () => {
    const entry = replayedEntry({ index: 1, role: "assistant", text: "Thirty days.", message_id: "a1", rating: "down" });
    if (entry.kind !== "assistant") throw new Error("not an answer");
    show(entry);
    expect(pressed()).toEqual(["false", "true"]);
  });

  it("is not a message the server gave no id, or a turn that ended without an answer", () => {
    const entry = replayedEntry({ index: 1, role: "assistant", text: "Let me look that up." });
    if (entry.kind !== "assistant") throw new Error("not an answer");
    expect(show(entry).queryByRole("button", { name: "Good answer" })).toBeNull();
    expect(applyEvent(assistantEntry("e2"), { type: "done" }).messageId).toBeNull();
  });
});
