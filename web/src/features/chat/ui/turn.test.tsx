// The parts of a turn a person acts on or waits for: the status line, the activity rail and the approval card.
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { type Approval, assistantEntry, type Step } from "../model/entry";
import { ActivityRail } from "./ActivityRail";
import { ApprovalCard } from "./ApprovalCard";
import { AssistantMessage } from "./AssistantMessage";
import { StatusLine, WAITING_AFTER_MS } from "./StatusLine";

const step = (over: Partial<Step> = {}): Step => ({
  callId: "c1", tool: "search_docs", label: "Search the knowledge base", subject: null, tier: "read_only", subagent: null, parentCallId: null, autoApproved: false,
  outcome: "ok", durationMs: 1200, summary: "6 results", connect: null, ...over,
});

const asked = (callId: string, subject: string) => step({ callId, tool: "run_subagent", label: "Ask a specialist", subject, summary: null });
const did = (callId: string, parentCallId: string, label: string) => step({ callId, parentCallId, label, subagent: "researcher" });
const nested = (row: Element) => [...row.querySelectorAll(".step-children .tool-activity-line")].map((line) => line.textContent);

describe("the status line", () => {
  afterEach(() => void vi.useRealTimers());

  it("says nobody has the turn yet after a while, and stops animating", () => {
    vi.useFakeTimers();
    const { container } = render(<StatusLine status="Working" started={false} since={Date.now()} />);
    expect(screen.getByRole("status").textContent).toBe("Working");
    act(() => void vi.advanceTimersByTime(WAITING_AFTER_MS));
    expect(screen.getByRole("status").textContent).toBe("Waiting to start");
    expect(container.querySelector(".shimmer")).toBeNull();
  });

  it("keeps saying what is happening once a worker has it", () => {
    vi.useFakeTimers();
    const { rerender, container } = render(<StatusLine status="Working" started={false} since={Date.now()} />);
    rerender(<StatusLine status="Working" started since={Date.now()} />);
    act(() => void vi.advanceTimersByTime(WAITING_AFTER_MS * 2));
    expect(screen.getByRole("status").textContent).toBe("Working");
    expect(container.querySelector(".shimmer")).not.toBeNull();
  });
});

describe("the activity rail", () => {
  it("animates only the running step, in the server's words", () => {
    const { container } = render(<ActivityRail steps={[step(), step({ callId: "c2", outcome: "running", durationMs: null, summary: null, label: "Calculate" })]} done={false} workedMs={0} />);
    expect([...container.querySelectorAll(".tool-activity-line")].map((row) => row.textContent)).toEqual(["Reads: Search the knowledge base6 results1 s", "Reads: Calculate"]);
    expect([...container.querySelectorAll(".shimmer")].map((node) => node.textContent)).toEqual(["Calculate"]);
  });

  it("does not call a very quick step zero seconds", () => {
    render(<ActivityRail steps={[step({ durationMs: 5 })]} done={false} workedMs={0} />);
    expect(screen.getByRole("listitem").textContent).toContain("<0.1 s");
  });

  it("says what each call is about, in the server's words, so two of one kind can be told apart", () => {
    const steps = [step({ label: "Follow a skill", subject: "shift-handover", summary: null }), step({ callId: "c2", label: "Read the system metrics", summary: null })];
    const { container } = render(<ActivityRail steps={steps} done={false} workedMs={0} />);
    expect([...container.querySelectorAll(".tool-activity-line")].map((row) => row.textContent)).toEqual([
      "Reads: Follow a skill · shift-handover1 s",
      "Reads: Read the system metrics1 s",
    ]);
  });

  it("says under a step why it did not work, and gives a long result a line of its own, where neither is cut", () => {
    const why = "Not a valid request: kind should be 'document' or 'pdf'";
    const long = "Nothing was posted: Facebook could not read the page behind that link";
    const steps = [
      step({ label: "Search files", subject: 'Google Drive · "cat photos"', outcome: "error", summary: why }),
      step({ callId: "c2", label: "Post", subject: "Facebook Page", summary: long }),
      step({ callId: "c3", label: "Search files", subject: 'Google Drive · "cats"', summary: "6 files" }),
    ];
    const { container } = render(<ActivityRail steps={steps} done={false} workedMs={0} />);
    expect([...container.querySelectorAll(".tool-activity-line")].map((row) => row.textContent)).toEqual([
      'Reads: Search files · Google Drive · "cat photos"Didn\'t work1 s',
      "Reads: Post · Facebook Page1 s",
      'Reads: Search files · Google Drive · "cats"6 files1 s',
    ]);
    expect([...container.querySelectorAll(".step-result")].map((line) => line.textContent)).toEqual([why, long]);
    expect(container.querySelector(".step-result.truncate")).toBeNull();
  });

  it("gives handing work to a specialist a shape of its own, named for a screen reader", () => {
    const steps = [step({ tool: "run_subagent", label: "Ask a specialist" }), step({ callId: "c2" }), step({ callId: "c3", tool: "run_subagent", outcome: "refused" })];
    const { container } = render(<ActivityRail steps={steps} done={false} workedMs={0} />);
    expect([...container.querySelectorAll(".tool-activity-line svg")].map((icon) => icon.getAttribute("data-icon"))).toEqual(["robot", "read_only", "lock"]);
    expect(container.querySelector(".tool-activity-line")?.textContent).toContain("Specialist: Ask a specialist");
  });

  it("folds to one line when the turn is over, and opens again", async () => {
    const { container } = render(<ActivityRail steps={[step(), step({ callId: "c2" })]} done workedMs={8300} />);
    expect(container.querySelector(".tool-activity-line")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /Worked for 8 s · 2 steps/ }));
    expect(container.querySelectorAll(".tool-activity-line")).toHaveLength(2);
  });

  it("nests each specialist's steps under the call that asked for them, also when two of one name run at once", () => {
    const { container } = render(
      // In the order they arrive: the two runs interleave, and here use one call id between them.
      <ActivityRail steps={[asked("p1", "metrics"), asked("p2", "history"), did("a", "p2", "List incidents"), did("a", "p1", "Read metrics"), did("b", "p2", "Read notes")]} done={false} workedMs={0} />,
    );
    const rows = [...container.querySelectorAll(".tool-activity > div > ul > li")];
    expect(rows.map((row) => row.querySelector(".step-subject")?.textContent)).toEqual([" · metrics", " · history"]);
    expect(rows.map(nested)).toEqual([[expect.stringContaining("Read metrics")], [expect.stringContaining("List incidents"), expect.stringContaining("Read notes")]]);
    expect(screen.queryByText(/subagent/)).toBeNull();
  });

  it("puts a specialist's calls under its name when no delegating call is named, and shows a refusal with a lock, not as an error", () => {
    const { container } = render(
      <ActivityRail
        steps={[step({ label: "Ask a specialist" }), step({ callId: "n1", subagent: "researcher" }), step({ callId: "c3", outcome: "refused", summary: null })]}
        done={false}
        workedMs={0}
      />,
    );
    expect(screen.getByText("Asked the researcher subagent")).toBeTruthy();
    const refused = [...container.querySelectorAll(".tool-activity-line")].at(-1);
    expect(refused?.textContent).toContain("Not allowed");
    expect(refused?.querySelector('[data-icon="lock"]')).not.toBeNull();
    expect(refused?.textContent).toContain("Blocked: ");
    expect(refused?.className).not.toContain("danger");
  });
});

const approval: Approval = {
  id: "apr_1",
  calls: [{ name: "create_ticket", args: { subject: "VPN down" } }],
  items: [{ call_id: "c1", tier: "mutating", title: "Create a support ticket", effect: 'Opens ticket "VPN down"', target: "Support queue", visible_to: "Support team", reversible: false }],
  approvableBy: null,
};

function card(canDecide = true, over: Partial<Approval> = {}) {
  const onDecide = vi.fn<(approved: boolean) => void>();
  return { onDecide, user: userEvent.setup(), ...render(<ApprovalCard approval={{ ...approval, ...over }} onDecide={onDecide} canDecide={canDecide} />) };
}

describe("the approval card", () => {
  it("never takes the focus, so Enter in a hurry cannot approve", async () => {
    const { user, onDecide } = card();
    expect(document.activeElement).toBe(document.body);
    await user.keyboard("{Enter}{Escape}");
    expect(onDecide).not.toHaveBeenCalled();
  });

  it.each([["{Enter}", true], ["{Escape}", false]])("answers %s while the card has the focus", async (key, approved) => {
    const { user, onDecide, container } = card();
    container.querySelector<HTMLElement>(".approval")?.focus();
    await user.keyboard(key);
    expect(onDecide).toHaveBeenCalledExactlyOnceWith(approved);
  });

  it("answers once for Enter on a button", async () => {
    const { user, onDecide } = card();
    screen.getByRole("button", { name: "Decline" }).focus();
    await user.keyboard("{Enter}");
    expect(onDecide).toHaveBeenCalledExactlyOnceWith(false);
  });

  it("keeps the tool's name and arguments behind Technical details", () => {
    const { container } = card();
    const details = container.querySelector("details");
    expect(details?.open).toBe(false);
    expect(details?.textContent).toContain("create_ticket");
    details?.remove();
    expect(container.textContent).not.toContain("create_ticket");
    expect(container.textContent).toContain("Changes data");
  });

  it("shows a person who may only read what is waiting, with no way to answer it", async () => {
    const { user, onDecide, container } = card(false);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
    expect(container.querySelector(".approval-question")?.textContent).toBe("This action is waiting for an approver");
    expect(container.querySelector(".approval-item")?.textContent).toContain("Create a support ticket");
    expect(container.querySelector(".approval-read-only")?.textContent).toContain("Only the team's approvers can answer it");
    // The shortcuts are the same answer by another road.
    container.querySelector<HTMLElement>(".approval")?.focus();
    await user.keyboard("{Enter}{Escape}");
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("shows an approver a call on somebody else's account with whose it is, and no way to answer it", async () => {
    const { user, onDecide, container } = card(true, { approvableBy: { accounts: ["lan@example.com"], you: false } });
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
    expect(container.querySelector(".approval-question")?.textContent).toBe("This action is waiting for the owner of lan@example.com");
    expect(container.querySelector(".approval-read-only")?.textContent).toContain("Only the owner of lan@example.com can answer it");
    container.querySelector<HTMLElement>(".approval")?.focus();
    await user.keyboard("{Enter}{Escape}");
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("lets the account's owner answer it", async () => {
    const { user, onDecide } = card(true, { approvableBy: { accounts: ["lan@example.com"], you: true } });
    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledExactlyOnceWith(true);
  });

  it("lays out what a call carries as labelled rows, each on its own lines, instead of the one-line sentence", () => {
    const withRows: Approval = {
      id: "apr_2",
      approvableBy: null,
      calls: [{ name: "log_incident", args: {} }],
      items: [
        {
          call_id: "c9",
          tier: "mutating",
          title: "Log an incident",
          effect: 'Records the incident "Checkout 502s": Mail reference: mp1. Sender reports: 502 since 09:10.',
          fields: [
            { label: "Incident", value: "Checkout 502s" },
            { label: "Details", value: "Mail reference: mp1.\nSender reports: 502 since 09:10." },
          ],
          target: "Incident log",
          visible_to: "Operations team",
          reversible: false,
        },
      ],
    };
    const { container } = render(<ApprovalCard approval={withRows} onDecide={vi.fn<(approved: boolean) => void>()} />);

    const rows = [...container.querySelectorAll(".approval-fields > div")].map((row) => [row.querySelector("dt")?.textContent, row.querySelector("dd")?.textContent]);
    expect(rows).toEqual([
      ["Incident", "Checkout 502s"],
      ["Details", "Mail reference: mp1.\nSender reports: 502 since 09:10."],
    ]);
    expect(container.querySelector(".approval-field-value")?.className).toContain("whitespace-pre-line");
    expect(container.textContent).not.toContain("Records the incident"); // the sentence is not said again beside its rows
  });

  it("shows the sentence when the server sent no rows, and says plainly that it cannot be undone", () => {
    const { container } = card();

    expect(container.querySelector(".approval-fields")).toBeNull();
    expect(container.querySelector(".approval-item p")?.textContent).toBe('Opens ticket "VPN down"');
    expect(container.querySelector(".approval-where")?.textContent).toBe("Support queue· Seen by Support teamCan't be undone");
  });

  it("names the mail the run is about, as text, above what it asks to do", () => {
    const { container } = render(
      <ApprovalCard approval={approval} onDecide={vi.fn<(approved: boolean) => void>()} mail={{ subject: "Checkout is down <b>now</b>", sender: "ann@customer.com" }} />,
    );

    expect(container.querySelector(".approval-about")?.textContent).toBe("About the mail “Checkout is down <b>now</b>” from ann@customer.com");
    expect(container.querySelector(".approval-about b")).toBeNull();
  });
});

const finishedWith = (steps: Step[]) => assistantEntry("a1", { status: null, steps, done: true });
const shown = (steps: Step[]) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, enabled: false } } })}>
      <AssistantMessage entry={finishedWith(steps)} onAsk={() => undefined} threadId="t1" />
    </QueryClientProvider>,
  ).container;

describe("a step that needs an app connected first", () => {
  const connect = { kind: "not_connected", app: "gmail", app_name: "Gmail", message: "Gmail is not connected for you or your team." };

  it("shows one connect card per app under the steps", () => {
    const container = shown([step({ callId: "c1", outcome: "refused", connect }), step({ callId: "c2", outcome: "refused", connect })]);

    expect(container.querySelectorAll(".connect-card")).toHaveLength(1);
    expect(container.querySelector(".connect-card")?.getAttribute("data-app")).toBe("gmail");
  });

  it("shows no card for a refusal of another kind", () => {
    expect(shown([step({ outcome: "refused" })]).querySelector(".connect-card")).toBeNull();
  });
});
