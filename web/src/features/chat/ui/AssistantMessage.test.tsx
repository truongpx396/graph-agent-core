import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Citation } from "@/shared/api";
import { type AssistantEntry, assistantEntry, replayedEntry } from "../model/entry";
import { AssistantMessage } from "./AssistantMessage";

const nothing = () => undefined;

function source(citation: Partial<Citation>) {
  const full: Citation = { marker: "[1]", doc_id: "d1", title: "Qdrant: Payload", text: "passage", score: 1, ...citation };
  const entry = assistantEntry("a1", { status: null, answer: "An answer [1].", citations: [full] });
  return render(<AssistantMessage entry={entry} onAsk={nothing} threadId="t1" />).container.querySelector(".citation-item")!;
}

describe("a source under an answer", () => {
  it("links its title to the original document, away from this page", () => {
    const link = source({ source_url: "https://qdrant.tech/documentation/manage-data/payload/" }).querySelector("a");
    expect(link?.textContent).toBe("Qdrant: Payload");
    expect(link?.getAttribute("href")).toBe("https://qdrant.tech/documentation/manage-data/payload/");
    expect(link?.getAttribute("target")).toBe("_blank");
    expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it.each([undefined, null, "javascript:alert(1)", "data:text/html,x", "/relative"])("is plain text for the address %s", (url) => {
    const item = source({ source_url: url });
    expect(item.querySelector("a")).toBeNull();
    expect(item.textContent).toContain("Qdrant: Payload");
  });
});

const message = (over: Parameters<typeof assistantEntry>[1]) => (
  <AssistantMessage entry={assistantEntry("a1", { status: null, ...over })} onAsk={nothing} threadId="t1" />
);

describe("an answer as it streams", () => {
  it("is rendered as markdown while it is still a draft", () => {
    const { container } = render(message({ draft: "# Title\n\n- one" }));
    expect(container.querySelector(".answer-text.draft-text h1")?.textContent).toBe("Title");
    expect(container.querySelector(".draft-text li")?.textContent).toBe("one");
  });

  it("stays the same elements when the draft is committed, so nothing flashes or fades again", () => {
    const view = render(message({ draft: "It is **42**." }));
    const strong = view.container.querySelector("strong");
    view.rerender(message({ answer: "It is **42**." }));
    expect(view.container.querySelector("strong")).toBe(strong);
    expect(view.container.querySelector(".draft-text")).toBeNull();
  });

  it("keeps what was committed before a pause when more streams after it", () => {
    const { container } = render(message({ answer: "Before.", draft: "After" }));
    expect([...container.querySelectorAll(".answer-text p")].map((node) => node.textContent)).toEqual(["Before.", "After"]);
  });

  it("does not animate a message replayed from history", () => {
    const { container } = render(message({ answer: "An old answer." }));
    expect(container.querySelector(".streamed, .fade-in")).toBeNull();
  });
});

describe("an answer reopened from the transcript", () => {
  const usage = {
    type: "usage" as const,
    model: "gemini/gemini-3-flash-preview",
    route: "medium",
    input_tokens: 60_000,
    output_tokens: 5_700,
    cached_input_tokens: 18_000,
    cost_usd: 0.03,
    model_calls: 4,
  };
  const step = {
    call_id: "c1",
    tool: "create_ticket",
    label: "Create a support ticket",
    subject: "Order 5521 never arrived",
    tier: "mutating" as const,
    auto_approved: false,
    outcome: "ok",
    duration_ms: 600,
    summary: "Ticket #88 created",
  };
  const reopened = (trail?: { steps: (typeof step)[]; worked_ms: number; usage?: typeof usage }) =>
    replayedEntry({ index: 1, role: "assistant", text: "I opened ticket #88.", message_id: "a1", ...(trail ? { trail } : {}) }) as AssistantEntry;

  it("shows the steps, the time it worked and the usage line the live page showed", async () => {
    const { container } = render(<AssistantMessage entry={reopened({ steps: [step], worked_ms: 17_000, usage })} onAsk={nothing} threadId="t1" />);

    const summary = container.querySelector(".activity-summary")!;
    expect(summary.textContent).toContain("Worked for 17 s · 1 step");
    expect(container.querySelector(".usage")?.textContent).toBe("gemini-3-flash-preview · medium tier · 65.7k tokens (18.0k cached) · $0.03");
    await userEvent.click(summary);
    expect(container.querySelector(".tool-activity")?.textContent).toContain("Create a support ticket");
    expect(container.querySelector(".tool-activity")?.textContent).toContain("Ticket #88 created");
  });

  it("shows only its text when the server kept no trail for it", () => {
    const { container } = render(<AssistantMessage entry={reopened()} onAsk={nothing} threadId="t1" />);
    expect(container.querySelector(".tool-activity")).toBeNull();
    expect(container.querySelector(".usage")).toBeNull();
  });
});
