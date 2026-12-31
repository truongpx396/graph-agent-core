// The features together, as a person uses them, against a fake API.
import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAuth } from "@/features/auth";
import { useChat } from "@/features/chat";
import { deferred, fakeApi, json, openStream, sse } from "@/test/fakeApi";
import { App } from "./App";
import { useLayout } from "./layout";
import { createQueryClient } from "./queryClient";
import { wire } from "./wiring";

let unwire = () => {};
afterEach(() => {
  unwire();
  window.location.hash = "";
  localStorage.clear();
  useLayout.setState({ folded: false, conversationsHidden: false, drawer: false });
});

const session = { thread_id: "t-old", title: "An older chat", created_at: "2026-01-01T00:00:00Z", last_active_at: "2026-01-01T00:00:00Z" };
const message = (index: number, role: string, text: string) => ({ index, role, text });
const run = (thread_id: string, title: string, labels: string[], waiting: boolean, stopped: "timeout" | "error" | null = null) => ({
  ...session, thread_id, title, domain: "support", shared: true, can_send: false, can_approve: false, system_run: true, labels, waiting, stopped,
});

const agent = (id: string, display_name: string) => ({ id, display_name, description: `What ${display_name} does. And more about it.`, icon: null, tools: [] });
const card = { runtime: "graph-agent-core", version: "4.3.0", api: "/openapi.json", agents: [agent("ecorp", "General Assistant"), agent("support", "Tier-1 Support Copilot")] };

function start(routes: Parameters<typeof fakeApi>[0] = {}) {
  const api = fakeApi({
    "GET /chat/sessions": () => json([session]),
    "GET /chat/approvals": () => json([]),
    "GET /v1/notices": () => json({ notices: [] }),
    "GET /v1/runtime": () => json(card),
    "GET /v1/knowledge/pages": () => json({ can_edit: false, reads_documents: false, pages: [] }),
    ...routes,
  });
  const queryClient = createQueryClient();
  unwire = wire(queryClient);
  void useAuth.getState().init();
  const view = render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>,
  );
  const element = (selector: string) => view.container.querySelector(selector) as HTMLInputElement;
  return { api, user: userEvent.setup(), element, container: view.container };
}

const identityMode = () => {
  document.head.innerHTML = `<meta name="agent-auth" content='{"mode":"identity","issuer":"https://a.test","audience":"x","scope":"s","client_id_prefix":"api-"}'>`;
};

describe("the page", () => {
  it("answers a typed message and refreshes the conversation list", async () => {
    const { api, user, element } = start({
      "POST /chat/stream/queued": () =>
        sse(
          { type: "tool_start", tool: "calculator", args: { expression: "21*2" }, call_id: "c1", label: "Calculate", tier: "read_only" },
          { type: "tool_end", tool: "calculator", call_id: "c1", outcome: "ok", duration_ms: 400, summary: "42" },
          { type: "token", content: "It is **42**." },
          { type: "citations", items: [{ marker: "[1]", doc_id: "d", title: "Support Hours", text: "", score: 1 }], ungrounded_claims_count: 0 },
          { type: "followups", items: ["And doubled?"] },
          { type: "usage", model: "ollama_chat/qwen2.5:7b", route: "local", input_tokens: 1900, output_tokens: 100, cached_input_tokens: 1200, cost_usd: 0.0021, model_calls: 2 },
          { type: "done" },
        ),
    });
    await user.type(element("#input"), "what is 21 * 2?{Enter}");
    expect((await screen.findByText("42")).closest("strong")).not.toBeNull();
    // The finished turn folds its steps away; a click shows them, named by the server.
    expect(element(".tool-activity-line")).toBeNull();
    await user.click(screen.getByRole("button", { name: /^Worked for .* · 1 step/ }));
    expect(element(".tool-activity-line").textContent).toBe("Reads: Calculate420.4 s");
    expect(element(".usage").textContent).toBe("qwen2.5:7b · default tier · 2.0k tokens (1.2k cached) · $0.0021");
    expect(element(".citations .citation-item").textContent).toBe("[1]Support Hours");
    // The box holds what was said and its sources; how it was reached and what it cost stand outside it.
    const inBox = (selector: string) => element(".answer-box").contains(element(selector));
    expect([".answer-text", ".citations", ".usage"].map(inBox)).toEqual([true, true, false]);
    expect(screen.getByRole("button", { name: "And doubled?" })).toBeTruthy();
    expect(element("#send").disabled).toBe(false);
    await waitFor(() => expect(api.sent("GET /chat/sessions").length).toBeGreaterThan(1));
    expect(api.sent("POST /chat/stream/queued")[0]?.headers).toMatchObject({ "X-Tenant-Id": "ecorp", "X-Principal-Id": "web-user", "X-Domain": "ecorp" });
  });

  it("asks for approval above the composer and answers the pause it showed", async () => {
    const item = { call_id: "c1", tier: "mutating", title: "Remember a fact about you", effect: 'Saves to your memory: "coffee"', target: "Your memory", visible_to: "Only you", reversible: false };
    const { api, user, element } = start({
      "POST /chat/stream/queued": () =>
        sse({ type: "approval_required", tool_calls: [{ name: "remember", args: { content: "coffee" } }], approval_id: "apr_1", items: [item] }),
      "POST /chat/resume": () => sse({ type: "token", content: "Noted." }, { type: "done" }),
    });
    await user.type(element("#input"), "remember coffee{Enter}");
    await screen.findByRole("button", { name: "Approve" });
    expect(element(".approval-question").textContent).toBe("Approve this action?");
    expect(element(".approval-item").textContent).toContain('Saves to your memory: "coffee"');
    expect(element(".approval-where").textContent).toBe("Your memory· Seen by Only youCan't be undone");
    // Outside the transcript, so it does not scroll away; the person can still type, but not send.
    expect(element("#messages .approval")).toBeNull();
    expect(element("#input").disabled).toBe(false);
    expect(element("#send").disabled).toBe(true);
    expect(element("#newChat").disabled).toBe(false);
    await user.click(screen.getByRole("button", { name: "Decline" }));
    expect(await screen.findByText("Noted.")).toBeTruthy();
    expect(api.sent("POST /chat/resume")[0]?.body).toEqual({ thread_id: useChat.getState().threadId, approved: false, approval_id: "apr_1" });
    expect(element(".declined").textContent).toBe("Declined: Remember a fact about you. Nothing was changed by it.");
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("says a conversation list that did not load can be tried again", async () => {
    let attempts = 0;
    const { user } = start({ "GET /chat/sessions": () => (attempts++ === 0 ? json({ detail: "down" }, 503) : json([session])) });
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "An older chat" })).toBeTruthy();
  });

  it("opens an older conversation, pages back through it and restores its pause", async () => {
    const { api, user, container } = start({
      "GET /chat/sessions/t-old/messages": (call) =>
        json(call.url.includes("before=50") ? [message(0, "user", "the first question")] : [message(50, "assistant", "a later answer")]),
      "GET /chat/sessions/t-old/pending_approval": () => json({ tool_calls: [{ name: "create_ticket", args: {} }], resumable: true }),
    });
    await user.click(await screen.findByRole("button", { name: "An older chat" }));
    expect(await screen.findByText("a later answer")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Approve" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Load earlier messages" }));
    expect(await screen.findByText("the first question")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load earlier messages" })).toBeNull();
    // Oldest history first, then what is live.
    expect([...container.querySelectorAll("#messages .msg")].map((node) => node.className.split(" ")[1])).toEqual(["user", "assistant", "assistant"]);
    expect(api.sent("GET /chat/sessions/t-old/messages").map((call) => call.url.split("?")[1])).toEqual(["limit=50", "limit=50&before=50"]);
  });

  it("follows a streaming answer, but not once the reader has scrolled up, until they send again", async () => {
    const stream = openStream();
    const { user, element } = start({ "POST /chat/stream/queued": () => stream.response });
    const box = element("#messages") as unknown as HTMLDivElement;
    let height = 1000;
    Object.defineProperties(box, { scrollHeight: { get: () => height }, clientHeight: { get: () => 200 } });
    await user.type(element("#input"), "hi{Enter}");
    stream.send({ type: "token", content: "one " });
    await waitFor(() => expect(box.scrollTop).toBe(1000));
    // No scroll event yet: the next token can arrive before the browser delivers it.
    box.scrollTop = 100;
    height = 1400;
    stream.send({ type: "token", content: "two" });
    await screen.findByText("two");
    expect(box.scrollTop).toBe(100);
    stream.send({ type: "done" });
    await waitFor(() => expect(element("#send").disabled).toBe(false));
    await user.type(element("#input"), "again{Enter}");
    await waitFor(() => expect(box.scrollTop).toBe(1400));
  });

  it("marks the open conversation in the list, and starts a new one from it", async () => {
    const { user, element, container } = start({
      "GET /chat/sessions/t-old/messages": () => json([message(0, "user", "an old question")]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
    });
    const older = await screen.findByRole("button", { name: "An older chat" });
    const fresh = () => container.querySelector('#sessionList [aria-current="page"]')?.textContent;
    expect(fresh()).toBe("New conversation");
    await user.click(older);
    expect(await screen.findByText("an old question")).toBeTruthy();
    expect(older.getAttribute("aria-current")).toBe("page");
    expect(fresh()).toBe("An older chat");
    await user.click(element("#newChat"));
    expect(older.getAttribute("aria-current")).toBeNull();
    expect(container.querySelectorAll("#messages .msg")).toHaveLength(0);
  });

  it("lists what needs the person in any domain, and opens it there with its card", async () => {
    const item = { call_id: "c1", tier: "mutating", title: "Create a support ticket", effect: "Opens a ticket", reversible: false };
    const { api, user, element } = start({
      "GET /chat/approvals": () => json([{ thread_id: "t-wait", session_title: "VPN down", domain: "support", approval_id: "apr_7", items: [item], resumable: true }]),
      "GET /chat/sessions/t-wait/messages": () => json([message(0, "user", "my VPN is down")]),
      "GET /chat/sessions/t-wait/pending_approval": () => json({ tool_calls: [{ name: "create_ticket", args: {} }], resumable: true, approval_id: "apr_7", items: [item] }),
    });
    await waitFor(() => expect(element("#nav-needs-you .needs-you-count")?.textContent).toBe("1"));
    await user.click(element("#nav-needs-you"));
    await user.click(await screen.findByRole("button", { name: /Create a support ticket.*Tier-1 Support Copilot · VPN down/ }));
    // Choosing it shows the chat, with the pause's card.
    expect(await screen.findByRole("button", { name: "Approve" })).toBeTruthy();
    expect(window.location.hash).toBe("");
    expect(element("#domainSelect").value).toBe("support");
    // Read and answered as that domain's: the server knows the conversation under no other.
    expect(api.sent("GET /chat/sessions/t-wait/messages")[0]?.headers["X-Domain"]).toBe("support");
    expect(api.sent("GET /chat/approvals")[0]?.url).toBe("/chat/approvals?domain=*&shared=true");
  });

  it("tells a waiting run by its mail's subject, then its playbook and reference, and a person's own chat by its title as before", async () => {
    const REF2 = "mpbd9b88297cf29dcdc66f2164b416a9";
    const run1 = { thread_id: "sysrun:w", session_title: `mail-incident-report · ${REF2}`, domain: "support", approval_id: "apr_1", items: [], resumable: true, shared: true };
    const { container } = start({
      "GET /chat/approvals": () =>
        json([
          { ...run1, mail_subject: "Checkout API returning 502 since 09:10 UTC" },
          { ...run1, thread_id: "sysrun:n", session_title: "mail-incident-report · nomail", approval_id: "apr_2" },
          { thread_id: "t-own", session_title: "Why is my VPN down? · urgent", domain: "support", approval_id: "apr_3", items: [], resumable: true },
        ]),
    });
    await waitFor(() => expect(container.querySelector("#nav-needs-you .needs-you-count")?.textContent).toBe("3"));
    await userEvent.setup().click(container.querySelector("#nav-needs-you") as HTMLElement);
    await screen.findByText("Checkout API returning 502 since 09:10 UTC");
    const [known, unknown, own] = [...container.querySelectorAll("#needsYou .needs-you-item")];

    expect(known?.querySelector(".needs-you-subject")?.textContent).toBe("Checkout API returning 502 since 09:10 UTC");
    // The reference tells runs apart only where the subject does not; the playbook's own name and the reference stay in the tooltip.
    expect(known?.querySelector(".needs-you-ref")).toBeNull();
    expect(known?.textContent).toContain("Incident report");
    expect(known?.querySelector("[title]")?.getAttribute("title")).toBe(`mail-incident-report · ${REF2}`);
    expect(unknown?.querySelector(".needs-you-subject")).toBeNull();
    expect(unknown?.querySelector(".needs-you-ref")?.textContent).toBe("nomail");
    expect(own?.querySelector(".needs-you-ref")).toBeNull();
    expect(own?.textContent).toContain("Why is my VPN down? · urgent");
  });

  it("lays a notice out by what it says: what happened, which mail it is about with its id, and the words that matter picked out", async () => {
    const REF3 = "mpbd9b88297cf29dcdc66f2164b416a9";
    const at = "2026-01-01T00:00:00Z";
    const notices = [
      { id: 4, domain: "ops", channel: "team-approvals", severity: "info", text: `A team run is waiting for an approver in ops: mail-incident-report · ${REF3}. Open it in the web client, under Needs you, to read what it wants to do and answer.`, thread_id: "sysrun:w", created_at: at },
      { id: 3, domain: "support", channel: "support-escalations", severity: "info", text: "[ecorp] Ticket #89 escalated by lead (f5d13509): Customer is requesting a refund.", thread_id: null, created_at: at },
      { id: 2, domain: "ops", channel: "ops-alerts", severity: "info", text: `Urgent outage report received from Northwind Retail (ref ${REF3}): Checkout API returning 502.`, thread_id: null, created_at: at },
      { id: 1, domain: null, channel: "team-mailbox", severity: "info", text: "Something we do not know how to lay out", thread_id: null, created_at: at },
    ];
    const known = { ...run("sysrun:w", `mail-incident-report · ${REF3}`, [], true), domain: "ops", mail_subject: "Checkout API returning 502 since 09:10 UTC" };
    const { container } = start({ "GET /v1/notices": () => json({ notices }), "GET /chat/sessions": () => json([session, known]) });
    await waitFor(() => expect(container.querySelector("#noticesButton .notices-count")?.textContent).toBe("4"));
    await userEvent.setup().click(container.querySelector("#noticesButton") as HTMLElement);
    await screen.findByText("Waiting for an approver");
    const [waiting, ticket, post, plain] = [...container.querySelectorAll("#notices .notice-item")];

    // The run: what happened, the mail's subject, then the playbook; the standing invitation stays but is muted.
    expect(waiting?.querySelector(".notice-run .notice-strong")?.textContent).toBe("Waiting for an approver");
    expect(waiting?.querySelector(".notice-subject")?.textContent).toBe("Checkout API returning 502 since 09:10 UTC");
    expect(waiting?.querySelector(".notice-playbook")?.textContent).toBe("Incident report");
    expect(waiting?.querySelector(".notice-ref")).toBeNull();
    expect(waiting?.querySelector(".notice-playbook")?.getAttribute("title")).toBe(`mail-incident-report · ${REF3}`);
    expect(waiting?.querySelector(".notice-detail")?.className).toContain("text-muted");
    // Another notice that names a mail by its reference gets the subject too, and a ticket and a reference stand out of the sentence.
    expect([...(ticket?.querySelectorAll(".notice-strong") ?? [])].map((node) => node.textContent).join("")).toBe("Ticket #89 escalated by lead (f5d13509)");
    expect(post?.querySelector(".notice-ref")?.textContent).toBe(REF3);
    expect(post?.querySelector(".notice-subject")?.textContent).toBe("About the mail: Checkout API returning 502 since 09:10 UTC");
    // A wording it does not know is the notice as it was.
    expect(plain?.textContent).toContain("Something we do not know how to lay out");
    expect(plain?.querySelector(".notice-subject")).toBeNull();
  });

  it("opens a conversation of the team's that this person may only read, and says so instead of offering a message box", async () => {
    const team = { ...session, thread_id: "t-team", title: "Mail review", shared: true, can_send: false, can_approve: false };
    const { api, user, element, container } = start({
      "GET /chat/sessions": () => json([team]),
      "GET /chat/sessions/t-team/messages": () => json([{ ...message(0, "user", "any news?"), author: "Bob (bob)" }]),
      "GET /chat/sessions/t-team/pending_approval": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: /Mail review/ }));
    expect(await screen.findByText("any news?")).toBeTruthy();
    expect(element("#sessionList .session-team").textContent).toBe("Team");
    expect(element("#messages .msg-author").textContent).toBe("Bob (bob)");
    expect(element("#readOnly").textContent).toContain("You can read this conversation");
    expect(container.querySelector("#input")).toBeNull();
    expect(api.sent("GET /chat/sessions")[0]?.url).toBe("/chat/sessions?domain=*&shared=true");
  });

  it("shows a team's paused action to a reader without the buttons that would answer it", async () => {
    const item = { call_id: "c1", tier: "mutating", title: "Create a support ticket", effect: "Opens a ticket", reversible: false };
    const team = { ...session, thread_id: "t-team", title: "Mail review", shared: true, can_send: false, can_approve: false };
    const { user, element, container } = start({
      "GET /chat/sessions": () => json([team]),
      "GET /chat/sessions/t-team/messages": () => json([message(0, "user", "System run: triage")]),
      "GET /chat/sessions/t-team/pending_approval": () => json({ tool_calls: [{ name: "create_ticket", args: {} }], resumable: true, approval_id: "apr_9", items: [item] }),
    });
    await user.click(await screen.findByRole("button", { name: /Mail review/ }));
    expect(await screen.findByText("This action is waiting for an approver")).toBeTruthy();
    expect(element(".approval-item").textContent).toContain("Create a support ticket");
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
    expect(element("#readOnly").textContent).toContain("waiting for an approver");
    expect(container.querySelector("#input")).toBeNull();
  });

  it("keeps what asks for the person in the navigation, so the conversation column holds the domain and the conversations", async () => {
    const { element, container } = start({ "GET /chat/approvals": () => json([{ thread_id: "t-wait", session_title: "VPN down", domain: "support", approval_id: "apr_7", items: [], resumable: true }]) });
    await waitFor(() => expect(element("#nav-needs-you .needs-you-count")?.textContent).toBe("1"));
    expect([...container.querySelectorAll("nav[aria-label=Pages] button")].map((node) => node.id)).toEqual(["nav-chat", "nav-needs-you", "nav-apps", "nav-connectors"]);
    expect(container.querySelector("#domainSidebar #needsYou, #domainSidebar #notices")).toBeNull();
    // jsdom lays nothing out, so this holds the classes that do it: the page is what scrolls, with a stacking context for what it holds.
    await userEvent.setup().click(element("#nav-needs-you"));
    expect([...element("#needsYou").classList]).toEqual(expect.arrayContaining(["relative", "min-h-0", "flex-1", "overflow-y-auto"]));
    expect(window.location.hash).toBe("#/needs-you");
  });

  it("says there is nothing waiting on its page, rather than an empty list", async () => {
    window.location.hash = "#/needs-you";
    start();
    expect((await screen.findByText("Nothing is waiting for you.")).className).toContain("needs-you-empty");
  });

  it("lists the team's notices critical first behind the bell, and opens the conversation a notice is about", async () => {
    const notices = [
      { id: 9, domain: null, channel: "mailbox-alerts", severity: "critical", text: "Held back: auth_failed from evil.example", thread_id: null, created_at: "2026-01-01T00:00:00Z" },
      { id: 8, domain: "support", channel: "support-runs", severity: "info", text: "A run is waiting under Needs you", thread_id: "sysrun:a", created_at: "2026-01-01T00:00:00Z" },
    ];
    const waitingRun = { ...run("sysrun:a", "support-tier1-triage · m1", [], true), can_send: true, can_approve: true };
    const { api, user, element, container } = start({
      "GET /chat/approvals": () => json([{ thread_id: "sysrun:a", session_title: "support-tier1-triage · m1", domain: "support", approval_id: "apr_1", items: [], resumable: true, shared: true }]),
      "GET /v1/notices": () => json({ notices }),
      "GET /chat/sessions": () => json([session, waitingRun]),
      "GET /chat/sessions/sysrun%3Aa/messages": () => json([message(0, "user", "System run: triage")]),
      "GET /chat/sessions/sysrun%3Aa/pending_approval": () => json(null),
    });
    await waitFor(() => expect(element("#noticesButton .notices-count")?.textContent).toBe("2"));
    // A critical one among the new: the count says so in red.
    expect(element("#noticesButton .notices-count").className).toContain("bg-danger");
    await user.click(element("#noticesButton"));
    await waitFor(() => expect(container.querySelector("#notices")?.textContent).toContain("Held back: auth_failed from evil.example"));
    const items = [...container.querySelectorAll("#notices li")];
    expect(items.map((node) => node.getAttribute("data-severity"))).toEqual(["critical", "info"]);
    expect(items[0]?.querySelector("button")).toBeNull();
    expect(items[0]?.textContent).toContain("Team · mailbox-alerts");
    await user.click(screen.getByRole("button", { name: /A run is waiting under Needs you/ }));
    expect(await screen.findByText("System run: triage")).toBeTruthy();
    expect(container.querySelector("#notices")).toBeNull();
    expect(element("#domainSelect").value).toBe("support");
    expect(api.sent("GET /chat/sessions/sysrun%3Aa/messages")[0]?.headers["X-Domain"]).toBe("support");
  });

  it("counts new notices until they are marked seen, and remembers that in this browser", async () => {
    const notices = [{ id: 5, domain: "support", channel: "support-escalations", severity: "info", text: "Ticket 7 escalated", thread_id: null, created_at: "2026-01-01T00:00:00Z" }];
    const first = start({ "GET /v1/notices": () => json({ notices }) });
    await waitFor(() => expect(first.element("#noticesButton .notices-count")?.textContent).toBe("1"));
    expect(first.element("#noticesButton .notices-count").className).not.toContain("bg-danger");
    await first.user.click(first.element("#noticesButton"));
    await screen.findByText(/Ticket 7 escalated/);
    await first.user.click(first.element("#noticesSeen"));
    expect(first.container.querySelector("#noticesButton .notices-count")).toBeNull();
    expect(first.container.querySelector("#notices .notice-new")).toBeNull();
  });

  it("counts nothing for someone who has no notices and no runs, and shows no runs list", async () => {
    const { container } = start();
    await screen.findByRole("button", { name: "An older chat" });
    expect(container.querySelector("#noticesButton .notices-count, #nav-needs-you .needs-you-count")).toBeNull();
    expect(container.querySelector("#systemRuns, #nav-runs")).toBeNull();
  });

  it("lists the runs a pipeline started apart from the person's conversations, with their tags and whether they wait", async () => {
    window.location.hash = "#/runs";
    const { element, container } = start({
      "GET /chat/sessions": () => json([run("sysrun:q", "support-tier1-triage · quiet", ["routine"], false), run("sysrun:w", "support-tier1-triage · bad", ["urgent", "suspected_attack"], true), session]),
    });
    await screen.findByText("bad");
    const runs = [...container.querySelectorAll("#systemRuns .system-run-item")];
    // The playbook is the name and the item's reference sits under it, no longer glued into one line.
    expect(runs.map((node) => [node.querySelector(".font-medium")?.textContent, node.querySelector(".system-run-ref")?.textContent])).toEqual([
      ["Support tier1 triage", "bad"],
      ["Support tier1 triage", "quiet"],
    ]);
    expect(runs.map((node) => node.querySelector('[data-icon="robot"]') !== null)).toEqual([true, true]); // every row says a pipeline started it
    expect([...(runs[0]?.querySelectorAll(".run-tag") ?? [])].map((node) => [node.textContent, node.getAttribute("data-tone")])).toEqual([
      ["Suspected attack", "danger"],
      ["Urgent", "warning"],
    ]);
    expect(runs[0]?.querySelector(".system-run-waiting")?.textContent).toContain("Waiting for an answer");
    expect(runs[1]?.querySelector(".run-tag")).toBeNull();
    expect(element("#pageTitle").textContent).toBe("System runs");
    expect([...container.querySelectorAll("#sessionList .session-item")].map((node) => node.textContent)).toEqual(["An older chat"]);
  });

  it("marks a run's state on the edge of its card: needs an answer, stopped or flagged as an attack, or nothing asked", async () => {
    window.location.hash = "#/runs";
    const { container } = start({
      "GET /chat/sessions": () =>
        json([
          run("sysrun:q", "support-tier1-triage · quiet", ["routine"], false),
          run("sysrun:w", "support-tier1-triage · asks", [], true),
          run("sysrun:a", "support-tier1-triage · attack", ["suspected_attack"], false),
          run("sysrun:s", "support-tier1-triage · late", [], false, "error"),
        ]),
    });
    await screen.findByText("quiet");
    const edge = (reference: string) =>
      [...container.querySelectorAll("#systemRuns .system-run-item")].find((node) => node.querySelector(".system-run-ref")?.textContent === reference)?.className ?? "";

    expect(edge("asks")).toContain("border-l-accent");
    expect(edge("late")).toContain("border-l-danger");
    expect(edge("attack")).toContain("border-l-danger");
    expect(edge("quiet")).toContain("border-l-line-strong");
  });

  const REF = "mpbd9b88297cf29dcdc66f2164b416a9";
  const SUBJECT = "Checkout API returning 502 since 09:10 UTC";

  it("names a run by the mail it is about when the server says which, and keeps the reference where it can still be found", async () => {
    const known = { ...run("sysrun:k", `mail-incident-report · ${REF}`, ["urgent"], true), mail_subject: SUBJECT };
    window.location.hash = "#/runs";
    const { container } = start({ "GET /chat/sessions": () => json([known, run("sysrun:u", "mail-incident-report · other", [], false)]) });
    await screen.findByText(SUBJECT);
    const [first, second] = [...container.querySelectorAll("#systemRuns .system-run-item")];

    expect(first?.querySelector(".system-run-subject")?.textContent).toBe(SUBJECT);
    expect(first?.querySelector(".system-run-playbook")?.textContent).toContain("Incident report");
    expect(first?.querySelector(".system-run-ref")).toBeNull();
    expect(first?.getAttribute("title")).toBe(`${SUBJECT} (mail-incident-report · ${REF})`);
    // Not allowed to read the team's mail, or not a stored message: the reference is all there is, as before.
    expect(second?.querySelector(".system-run-subject")).toBeNull();
    expect(second?.querySelector(".system-run-ref")?.textContent).toBe("other");
  });

  it("puts a run's state on a row of its own, so it never takes the title's room", async () => {
    window.location.hash = "#/runs";
    const { container } = start({ "GET /chat/sessions": () => json([run("sysrun:w", `mail-incident-report · ${REF}`, ["urgent"], true), run("sysrun:s", "mail-incident-report · late", [], false, "timeout")]) });
    await screen.findByText(REF);
    const [waiting, stopped] = [...container.querySelectorAll("#systemRuns .system-run-item")];

    for (const item of [waiting, stopped]) {
      const titleRow = item?.querySelector(".font-medium")?.parentElement;
      expect(titleRow?.querySelector(".system-run-waiting, .system-run-stopped")).toBeNull();
    }
    // With the event's tags; the domain is in the line above, since it is a fact and not a state.
    const row = waiting?.querySelector(".system-run-waiting")?.parentElement;
    expect([...(row?.children ?? [])].map((node) => node.className.split(" ")[0])).toEqual(["system-run-waiting", "run-tags"]);
    expect(stopped?.querySelector(".system-run-stopped")?.textContent).toBe("Stopped: timed out");
  });

  it("tags each run with the domain it belongs to, apart from what its event was flagged with", async () => {
    window.location.hash = "#/runs";
    const { container } = start({
      "GET /chat/sessions": () => json([{ ...run("sysrun:o", "mail-incident-report · a", ["urgent"], false), domain: "ops" }, run("sysrun:s", "mail-customer-complaint · b", [], false)]),
    });
    await screen.findByText("a");
    const cards = [...container.querySelectorAll("#systemRuns .system-run-item")];

    expect(cards.map((node) => [node.querySelector(".system-run-domain")?.textContent, node.querySelector(".system-run-domain")?.getAttribute("data-domain")])).toEqual([
      ["ops", "ops"],
      ["Tier-1 Support Copilot", "support"],
    ]);
    expect([...(cards[0]?.querySelectorAll(".run-tag") ?? [])].map((node) => node.textContent)).toEqual(["Urgent"]);
    expect(cards[1]?.querySelectorAll(".run-tag")).toHaveLength(0);
  });

  it("shows a title that is not `playbook · reference` whole, as it was", async () => {
    window.location.hash = "#/runs";
    const { container } = start({ "GET /chat/sessions": () => json([run("sysrun:o", "An older run's title", [], false)]) });
    await screen.findByText("An older run's title");

    expect(container.querySelector("#systemRuns .system-run-ref")).toBeNull();
  });

  it("says a run stopped before it finished, after the waiting ones, and in the conversation itself with what can be done", async () => {
    const stopped = { ...run("sysrun:s", "support-tier1-triage · late", [], false, "timeout"), can_send: true, can_approve: true };
    window.location.hash = "#/runs";
    const { user, element, container } = start({
      "GET /chat/sessions": () => json([run("sysrun:q", "support-tier1-triage · quiet", [], false), stopped, run("sysrun:w", "support-tier1-triage · asks", [], true)]),
      "GET /chat/sessions/sysrun%3As/messages": () =>
        json([{ ...message(0, "system", "Started by the deployment's pipeline, not a person: the support-tier1-triage playbook for item late."), origin: "system_run" }]),
      "GET /chat/sessions/sysrun%3As/pending_approval": () => json(null),
    });
    await screen.findByText("late");
    const runs = [...container.querySelectorAll("#systemRuns .system-run-item")];
    expect(runs.map((node) => node.querySelector(".system-run-ref")?.textContent)).toEqual(["asks", "late", "quiet"]);
    expect(runs[1]?.querySelector(".system-run-stopped")?.textContent).toBe("Stopped: timed out");
    expect([...container.querySelectorAll("#systemRuns h3")].map((node) => node.textContent)).toEqual(["Waiting for an answer (1)", "Stopped before it finished (1)", "No answer needed (1)"]);
    await user.click(runs[1] as HTMLElement);
    expect((await screen.findByText(/the support-tier1-triage playbook for item late/)).closest(".run-start")?.textContent).toContain("Started by the pipeline");
    expect(element("#messages .msg.user")).toBeNull();
    expect(element("#runStopped").textContent).toContain("Stopped: timed out.");
    expect(element("#runStopped").textContent).toContain("send a message to continue it");
    // Laid out as the chat is, and a part of System runs: the runs are beside it, not the person's own conversations, and no questions to try.
    expect(element("#nav-runs").getAttribute("aria-current")).toBe("page");
    expect(element("#nav-chat").getAttribute("aria-current")).toBeNull();
    expect(putAway(element("#domainSidebar"))).toBe(false);
    expect([...container.querySelectorAll("#domainSidebar #systemRuns .system-run-item")].map((node) => node.getAttribute("aria-current"))).toEqual([null, "page", null]);
    expect(element("#newChat").closest("[hidden]")).not.toBeNull();
    expect(container.querySelector("#tryAsking")).toBeNull();
    expect(element("#input").placeholder).toBe("Reply to this run");
    // The list can be put away while one is read, and comes back when none is.
    await user.click(element("#conversationsToggle"));
    expect(putAway(element("#domainSidebar"))).toBe(true);
    await user.click(element("#nav-chat"));
    await user.click(element("#nav-runs"));
    expect(putAway(element("#domainSidebar"))).toBe(false);
    expect(element("#noRunOpen").textContent).toContain("Choose a run");
  });

  it("lays a run's opening out as the playbook, the item and the flags when the server sends the parts", async () => {
    const sentence = "Started by the deployment's pipeline, not a person: the mail-customer-complaint playbook for item mp39. Flagged: needs reply.";
    window.location.hash = "#/runs";
    const { user } = start({
      "GET /chat/sessions": () => json([run("sysrun:p", "mail-customer-complaint · mp39", ["needs_reply"], false)]),
      "GET /chat/sessions/sysrun%3Ap/messages": () =>
        json([{ ...message(0, "system", sentence), origin: "system_run", start: { playbook: "mail-customer-complaint", reference: "mp39", labels: ["needs_reply"] } }]),
      "GET /chat/sessions/sysrun%3Ap/pending_approval": () => json(null),
    });
    await user.click(await screen.findByText("mp39"));

    // The playbook is now named in the list's row as well as on the start card: the card is the one with the `run-start` class.
    const opening = (await waitFor(() => {
      const found = document.querySelector(".run-start");
      expect(found).not.toBeNull();
      return found;
    })) as HTMLElement;
    expect(opening.querySelector(".run-start-playbook")?.textContent).toBe("mail-customer-complaint");
    expect(opening.querySelector(".run-tag")?.textContent).toBe("Needs reply");
    expect(opening.textContent).not.toContain("Started by the deployment's pipeline");
  });

  it("tells a reader of a stopped run that an approver can continue it", async () => {
    window.location.hash = "#/runs";
    const { user, element } = start({
      "GET /chat/sessions": () => json([run("sysrun:s", "support-tier1-triage · late", [], false, "error")]),
      "GET /chat/sessions/sysrun%3As/messages": () => json([]),
      "GET /chat/sessions/sysrun%3As/pending_approval": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: /Support tier1 triage.*late/ }));
    await waitFor(() => expect(element("#runStopped")?.textContent).toContain("Stopped: failed."));
    expect(element("#runStopped").textContent).toContain("an approver can send a message to continue it");
  });

  it("shows a run a pipeline started as it works, though this page never started it", async () => {
    let asked = 0;
    window.location.hash = "#/runs";
    const { api, user, element } = start({
      "GET /chat/sessions": () => json([run("sysrun:l", "mail-customer-complaint · m1", [], false)]),
      "GET /chat/sessions/sysrun%3Al/messages": () => json([{ ...message(0, "system", "Started by the deployment's pipeline, not a person."), origin: "system_run" }]),
      "GET /chat/sessions/sysrun%3Al/pending_approval": () => json(null),
      // Running when the conversation is opened, over once it has been read.
      "GET /chat/sessions/sysrun%3Al/live": () => json((asked += 1) === 1 ? { request_id: "r-live" } : null),
      "GET /chat/stream/r-live": () =>
        sse(
          { type: "status", state: "started" },
          { type: "tool_start", tool: "read_mail", args: { ref: "m1" }, call_id: "c1", label: "Read the email", tier: "read_only" },
          { type: "tool_end", tool: "read_mail", call_id: "c1", outcome: "ok", duration_ms: 20, summary: "read" },
          { type: "token", content: "A ticket is proposed." },
          { type: "done" },
        ),
    });
    await user.click(await screen.findByRole("button", { name: /Customer complaint.*m1/ }));
    await waitFor(() => expect(element("#messages").textContent).toContain("A ticket is proposed."));
    // Read from its first event: what it did before this page opened it is there too.
    expect(api.sent("GET /chat/stream/r-live")[0]?.headers["Last-Event-ID"]).toBeUndefined();
    await waitFor(() => expect(element("#send")?.disabled ?? false).toBe(false));
  });

  it("lists the playbook's steps beside the context ring, with what each came to and a run that loaded another", async () => {
    const steps = {
      skill: "mail-customer-complaint",
      loaded: false,
      also_loaded: ["support-tier1-triage"],
      phase: "ended",
      steps: [
        { title: "Call read_mail with the reference", tools: [{ name: "read_mail", label: "Read the email" }], status: "done" },
        { title: "Read the checks before the message", tools: [], status: "untracked" },
        { title: "Call count_similar_mail", tools: [{ name: "count_similar_mail", label: "Count similar emails" }], status: "skipped" },
      ],
    };
    window.location.hash = "#/runs";
    const { user, element, container } = start({
      "GET /chat/sessions": () => json([run("sysrun:p", "mail-customer-complaint · m2", [], false), session]),
      "GET /chat/sessions/sysrun%3Ap/messages": () => json([]),
      "GET /chat/sessions/sysrun%3Ap/pending_approval": () => json(null),
      "GET /chat/sessions/sysrun%3Ap/steps": () => json(steps),
      "GET /chat/sessions/t-old/messages": () => json([]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
      "GET /chat/sessions/t-old/steps": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: /Customer complaint.*m2/ }));
    await user.click(await screen.findByRole("button", { name: "Playbook steps: 2 of 3 steps done · 1 verified by a tool, 1 judgment, unverified" }));
    expect(element("#playbookSteps").textContent).toContain("mail-customer-complaint");
    // The run ended, so the step with no tool is one it moved past: counted, with a mark of its own, and said to be unverified.
    expect(element("#playbookSummary").textContent).toBe("2 of 3 steps done · 1 verified by a tool, 1 judgment, unverified");
    expect(element("#stepsButton").getAttribute("title")).toBe("2 of 3 steps done · 1 verified by a tool, 1 judgment, unverified");
    expect(element("#stepsButton").textContent).toBe("2/3");
    expect(container.querySelector("#playbookSteps .playbook-untracked")?.textContent).toBe("Judgment: passed, not verifiable");
    expect(container.querySelector('#playbookSteps [data-status="untracked"]')?.getAttribute("data-judged")).toBe("true");
    expect(container.querySelector('#playbookSteps [data-status="done"]')?.getAttribute("data-judged")).toBeNull();
    expect(element("#playbookPhase").textContent).toBe("Finished");
    expect(element("#playbookNotLoaded").textContent).toBe("The agent loaded support-tier1-triage instead of this playbook.");
    const items = [...container.querySelectorAll("#playbookSteps .playbook-step")];
    expect(items.map((node) => node.getAttribute("data-status"))).toEqual(["done", "untracked", "skipped"]);
    expect(items[0]?.textContent).toContain("1. Call read_mail with the reference");
    expect(items[0]?.textContent).toContain("Read the email");
    await user.keyboard("{Escape}");
    expect(container.querySelector("#playbookSteps")).toBeNull();
    // A conversation that follows no playbook has no button.
    await user.click(element("#nav-chat"));
    await user.click(screen.getByRole("button", { name: /An older chat/ }));
    await waitFor(() => expect(container.querySelector("#stepsButton")).toBeNull());
  });

  it("says which of a step's tools ran, what each call was about, and that a step with a condition that did not run is not a miss", async () => {
    const steps = {
      skill: "mail-incident-report",
      loaded: true,
      also_loaded: [],
      phase: "ended",
      steps: [
        {
          title: "Look it up",
          status: "done",
          tools: [
            { name: "run_subagent", label: "Ask a specialist", state: "ran", count: 2 },
            { name: "fetch_metrics_summary", label: "Read the system metrics", state: "not_run", count: 0 },
          ],
          calls: [{ call_id: "c1", tool: "run_subagent", label: "Ask a specialist", subject: "metrics-researcher: Check current telemetry", summary: null }],
        },
        {
          title: "Check the vendor's own word",
          when: "a vendor or dependency is named",
          status: "skipped",
          tools: [{ name: "check_vendor_status_page", label: "Check a vendor's status page", state: "not_run", count: 0 }],
          calls: [],
        },
        {
          title: "Check the vendor again",
          status: "done",
          tools: [{ name: "check_vendor_status_page", label: "Check a vendor's status page", state: "ran", count: 1 }],
          calls: [{ call_id: "c2", tool: "check_vendor_status_page", label: "Check a vendor's status page", subject: "snugdot.com", summary: "page read" }],
        },
      ],
    };
    window.location.hash = "#/runs";
    const { user, element, container } = start({
      "GET /chat/sessions": () => json([run("sysrun:q", "mail-incident-report · m3", [], false), session]),
      "GET /chat/sessions/sysrun%3Aq/messages": () => json([]),
      "GET /chat/sessions/sysrun%3Aq/pending_approval": () => json(null),
      "GET /chat/sessions/sysrun%3Aq/steps": () => json(steps),
      "GET /chat/sessions/t-old/messages": () => json([]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
      "GET /chat/sessions/t-old/steps": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: /Incident report.*m3/ }));
    // Two steps ran a tool, one with a condition did not: it is not what the button flags (the border stays the quiet one).
    const button = await screen.findByRole("button", { name: "Playbook steps: 2 of 3 steps done" });
    expect(button.className).not.toContain("border-warning");
    await user.click(button);
    const items = [...container.querySelectorAll("#playbookSteps .playbook-step")];
    // Which of the two tools ran, said in words and not only by a mark.
    expect(items[0]?.querySelector(".playbook-count")?.textContent).toBe(" — 1 of 2 tools ran");
    expect([...items[0]!.querySelectorAll("[data-state]")].map((node) => node.getAttribute("data-state"))).toEqual(["ran", "not_run"]);
    expect(items[0]?.textContent).toContain("Ask a specialist · metrics-researcher: Check current telemetry");
    // The condition is the skill's own words, and the step is not marked as a miss.
    expect(items[1]?.querySelector(".playbook-when")?.textContent).toBe("Only when a vendor or dependency is named");
    expect(items[1]?.getAttribute("title")).toBe("Not run: it applies only when its condition holds");
    // What a call was about is on the step, so a page that is not the one the step meant can be seen.
    expect(items[2]?.querySelector(".playbook-call")?.textContent).toBe("Check a vendor's status page · snugdot.com — page read");
    expect(element("#playbookSteps").textContent).toContain("not that the step was done well");
  });

  it("opens a conversation from its own address, as a Slack notice links to it, and then forgets the address", async () => {
    window.location.hash = "#/c/support/sysrun%3Aa";
    const linked = run("sysrun:a", "support-tier1-triage · m1", [], false);
    const { api, element } = start({
      "GET /chat/sessions": () => json([session, linked]),
      "GET /chat/sessions/sysrun%3Aa/messages": () => json([message(0, "user", "System run: triage")]),
      "GET /chat/sessions/sysrun%3Aa/pending_approval": () => json(null),
    });
    expect(await screen.findByText("System run: triage")).toBeTruthy();
    expect(element("#domainSelect").value).toBe("support");
    expect(element("#readOnly").textContent).toContain("You can read this conversation");
    expect(api.sent("GET /chat/sessions/sysrun%3Aa/messages")[0]?.headers["X-Domain"]).toBe("support");
    expect(window.location.hash).toBe("");
  });

  it("ignores an address in a domain this deployment does not have", async () => {
    window.location.hash = "#/c/nowhere/t-old";
    const { api } = start();
    await screen.findByRole("button", { name: "An older chat" });
    await waitFor(() => expect(window.location.hash).toBe(""));
    expect(api.sent("GET /chat/sessions/t-old/messages")).toEqual([]);
  });

  it("groups conversations by domain, the other domains folded", async () => {
    const { element, container } = start({ "GET /chat/sessions": () => json([{ ...session, domain: "ecorp" }, { ...session, thread_id: "t-s", title: "A ticket", domain: "support" }]) });
    await screen.findByRole("button", { name: "An older chat" });
    expect(container.querySelector(".other-domain summary")?.textContent).toBe("Tier-1 Support Copilot (1)");
    expect((element(".other-domain") as unknown as HTMLDetailsElement).open).toBe(false);
  });

  it("starts on the first domain the deployment enables when the default one is not among them", async () => {
    const { element, container } = start({ "GET /v1/runtime": () => json({ ...card, agents: [agent("finance", "Finance / Payment control")] }) });

    await screen.findByRole("option", { name: "Finance / Payment control" });

    await waitFor(() => expect(element("#domainSelect").value).toBe("finance"));
    expect([...(container.querySelector("#domainSelect") as HTMLSelectElement).options].map((option) => option.value)).toEqual(["finance"]);
  });

  it("takes /compact as a command: it compacts this conversation and is never sent as a message", async () => {
    const { api, user, element, container } = start({
      "POST /chat/stream/queued": () => sse({ type: "token", content: "four" }, { type: "done" }),
      "POST /chat/compact": () => sse({ type: "compacted" }, { type: "system_note", content: "Summarized 1 earlier turn." }, { type: "done" }),
    });
    await screen.findByRole("option", { name: "General Assistant" });
    await user.type(element("#input"), "2+2?{Enter}");
    await waitFor(() => expect(element("#send").disabled).toBe(false));

    await user.type(element("#input"), "/com");
    expect(element("#commandHint").textContent).toContain("/compact");
    await user.type(element("#input"), "pact{Enter}");

    await waitFor(() => expect(element("#send").disabled).toBe(false));
    expect(api.sent("POST /chat/compact")[0]?.body).toEqual({ thread_id: useChat.getState().threadId });
    expect(api.sent("POST /chat/stream/queued")).toHaveLength(1);
    expect(container.querySelector("#messages .msg.system")?.textContent).toBe("Summarized 1 earlier turn.");
    // The command leaves no empty reply behind: the one assistant message is the real answer's.
    expect(useChat.getState().entries.filter((entry) => entry.kind === "assistant")).toHaveLength(1);
  });

  it("says there is nothing to compact in a new conversation without asking the server", async () => {
    const { api, user, element, container } = start();
    await screen.findByRole("option", { name: "General Assistant" });
    await user.type(element("#input"), "/compact{Enter}");
    await user.type(element("#input"), "/compact{Enter}");
    expect([...container.querySelectorAll("#messages .msg.system")].map((node) => node.textContent)).toEqual(["There is nothing to compact yet.", "There is nothing to compact yet."]);
    expect(api.sent("POST /chat/compact")).toHaveLength(0);
  });

  it("offers autonomous mode only where something can be automated, says what ran unasked, and goes off with the conversation", async () => {
    const tools = [{ name: "add_ticket_comment", label: "Add a comment to a ticket", tier: "mutating", auto_approve: true }];
    const automatic = { ...card, agents: [{ ...agent("ecorp", "General Assistant"), tools }, agent("support", "Tier-1 Support Copilot")] };
    const { api, user, element } = start({
      "GET /v1/runtime": () => json(automatic),
      "POST /chat/stream/queued": () =>
        sse(
          { type: "tool_start", tool: "add_ticket_comment", args: {}, call_id: "c1", label: "Add a comment to a ticket", tier: "mutating", auto_approved: true },
          { type: "tool_end", tool: "add_ticket_comment", call_id: "c1", outcome: "ok", duration_ms: 400 },
          { type: "token", content: "Added." },
          { type: "done" },
        ),
    });
    const toggle = await screen.findByRole<HTMLInputElement>("checkbox", { name: "Autonomous" });
    expect(toggle.checked).toBe(false);
    await user.type(element("#input"), "one{Enter}");
    await waitFor(() => expect(element("#send").disabled).toBe(false));
    expect(api.sent("POST /chat/stream/queued")[0]?.body).not.toHaveProperty("autonomous");

    await user.click(toggle);
    expect(element("#autonomousHint").textContent).toContain("Add a comment to a ticket");
    await user.type(element("#input"), "two{Enter}");
    await waitFor(() => expect(element("#send").disabled).toBe(false));
    expect(api.sent("POST /chat/stream/queued")[1]?.body).toMatchObject({ autonomous: true });
    expect(element(".msg-mode").closest(".msg.user")?.textContent).toBe("twoAutonomous");
    expect(screen.getAllByRole("button", { name: /1 step · 1 without asking/ })).toHaveLength(2);

    act(() => useChat.getState().startFresh());
    expect(toggle.checked).toBe(false);
  });

  it("has no autonomous switch where the server lists nothing to automate", async () => {
    const { element } = start();
    await screen.findByRole("option", { name: "General Assistant" });
    expect(element("#autonomous")).toBeNull();
  });

  it("takes Shift+Enter as a new line, Enter as send and Esc as stop", async () => {
    const stream = openStream();
    const { api, user, element } = start({ "POST /chat/stream/queued": () => stream.response, "POST /chat/cancel": () => sse({ type: "done" }) });
    await user.type(element("#input"), "one{Shift>}{Enter}{/Shift}two{Enter}");
    expect(api.sent("POST /chat/stream/queued")[0]?.body).toMatchObject({ message: "one\ntwo" });
    await user.type(element("#input"), "{Escape}");
    await waitFor(() => expect(api.sent("POST /chat/cancel")).toHaveLength(1));
    stream.send({ type: "error", code: "cancelled", content: "cancelled" });
    stream.close();
  });

  it("does not switch conversations while a turn is streaming", async () => {
    const stream = openStream();
    const { user, element } = start({ "POST /chat/stream/queued": () => stream.response });
    const older = await screen.findByRole<HTMLButtonElement>("button", { name: "An older chat" });
    await user.type(element("#input"), "hi{Enter}");
    await waitFor(() => expect(older.disabled).toBe(true));
    expect(element("#newChat").disabled).toBe(true);
    stream.send({ type: "done" });
    stream.close();
    await waitFor(() => expect(older.disabled).toBe(false));
  });

  it("holds a restored pause back until its history is on screen", async () => {
    const page = deferred();
    const { user, container } = start({
      "GET /chat/sessions/t-old/messages": () => page.response,
      "GET /chat/sessions/t-old/pending_approval": () => json({ tool_calls: [{ name: "create_ticket", args: {} }], resumable: true }),
    });
    await user.click(await screen.findByRole("button", { name: "An older chat" }));
    await waitFor(() => expect(useChat.getState().turn?.phase).toBe("paused"));
    expect(container.querySelectorAll("#messages .msg")).toHaveLength(0);
    page.release(json([message(0, "user", "open a ticket")]));
    expect(await screen.findByText("open a ticket")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
  });

  it("starts a new conversation under the new domain, even while one is paused", async () => {
    const { api, user, element, container } = start({
      "POST /chat/stream/queued": () => sse({ type: "approval_required", tool_calls: [{ name: "remember", args: {} }] }),
    });
    await user.type(element("#input"), "hi{Enter}");
    await screen.findByRole("button", { name: "Approve" });
    const thread = useChat.getState().threadId;
    await user.selectOptions(element("#domainSelect"), "support");
    expect(useChat.getState().threadId).not.toBe(thread);
    expect(container.querySelectorAll("#messages .msg")).toHaveLength(0);
    expect(element("#send").disabled).toBe(false);
    await waitFor(() => expect(api.sent("GET /chat/sessions").at(-1)?.headers["X-Domain"]).toBe("support"));
    expect(container.querySelector(".empty-conversation")?.textContent).toContain("What Tier-1 Support Copilot does.");
  });

  it.each(["tenant", "principal"])("starts a new conversation when the %s changes, since the old one is someone else's", async (field) => {
    // The server answers another caller's send on a thread with a 404.
    vi.spyOn(window, "prompt").mockReturnValue("someone-else");
    const { api, user, element, container } = start({ "POST /chat/stream/queued": () => sse({ type: "done" }) });
    await user.type(element("#input"), "hi{Enter}");
    await waitFor(() => expect(useChat.getState().turn).toBeNull());
    const thread = useChat.getState().threadId;
    await user.selectOptions(element(`#${field}`), "__add_new__");
    expect(useChat.getState().threadId).not.toBe(thread);
    expect(container.querySelectorAll("#messages .msg")).toHaveLength(0);
    const header = field === "tenant" ? "X-Tenant-Id" : "X-Principal-Id";
    await waitFor(() => expect(api.sent("GET /chat/sessions").at(-1)?.headers[header]).toBe("someone-else"));
  });

  it("follows each upload, and shows a refused file's own reason", async () => {
    const { user, element } = start({
      "POST /ingest/upload": () => json([{ filename: "a.pdf", job_id: "j1" }, { filename: "b.pdf", job_id: null, error: "not a PDF" }]),
      "GET /ingest/stream/j1": () => sse({ type: "started" }, { type: "done", chunks: 3 }),
    });
    await user.click(element("#documentsButton"));
    expect((element("#uploadPanel") as unknown as HTMLDialogElement).open).toBe(true);
    await user.upload(element("#uploadFiles"), [new File(["a"], "a.pdf"), new File(["b"], "b.pdf")]);
    await user.click(element("#uploadSubmit"));
    expect(await screen.findByText("✓ indexed (3 chunks)")).toBeTruthy();
    expect(screen.getByText("✕ not a PDF")).toBeTruthy();
  });

  it("keeps an upload going when the dialog is closed, and the button says what is left and what failed", async () => {
    const progress = openStream();
    const { user, element } = start({
      "POST /ingest/upload": () => json([{ filename: "a.pdf", job_id: "j1" }]),
      "GET /ingest/stream/j1": () => progress.response,
    });
    await user.click(element("#documentsButton"));
    await user.upload(element("#uploadFiles"), [new File(["a"], "a.pdf")]);
    await user.click(element("#uploadSubmit"));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(element("#documentsButton").textContent).toBe("Upload documents · 1 processing"));
    progress.send({ type: "error", content: "unreadable" });
    progress.close();
    await waitFor(() => expect(element("#documentsButton").textContent).toBe("Upload documents · 1 failed"));
    // Once it has been looked at, it is not news.
    await user.click(element("#documentsButton"));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(element("#documentsButton").textContent).toBe("Upload documents"));
  });

  it("shows who to sign in as, not the pickers, in identity mode", async () => {
    identityMode();
    const { api, element, container } = start();
    expect(await screen.findByText("Sign in to chat.")).toBeTruthy();
    expect(element("#authOrg")).toBeTruthy();
    // Nor is an upload offered that could only be refused.
    await waitFor(() => expect(element("#documentsButton")).toBeNull());
    expect(container.querySelector("#tenant, #principal")).toBeNull();
    // Signed out, the list could only be refused: it is not asked for, and offers no retry that cannot work.
    expect(screen.getByText("Sign in to see your conversations.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(api.sent("GET /chat/sessions")).toHaveLength(0);
  });

  it("asks for a new sign-in, not a retry, when the sign-in has stopped working", async () => {
    identityMode();
    sessionStorage.setItem("graph-agent-core:access-token", ["e30", btoa(JSON.stringify({ name: "alice" })), "sig"].join("."));
    const { api } = start({ "GET /chat/sessions": () => json({ code: "unauthenticated", message: "Sign in." }, 401) });
    expect(await screen.findByText("Sign in to see your conversations.")).toBeTruthy();
    expect(screen.getByText("Your sign-in is no longer valid. Sign in again.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(api.sent("GET /chat/sessions")).toHaveLength(1);
  });
});

/** jsdom applies no stylesheet: a wide window hides the column by this class, and a phone's drawer keeps it. */
const putAway = (element: HTMLElement) => element.classList.contains("desk:hidden");

describe("the pages", () => {
  it("opens Slack notices from the navigation, keeps a half-typed message while there, and comes back to it", async () => {
    const { api, user, element } = start({ "GET /v1/connectors": () => json({ connectors: [], can_edit: true }) });
    await user.type(element("#input"), "a half-typed question");

    await user.click(screen.getByRole("button", { name: "Slack notices" }));

    expect(await screen.findByRole("heading", { name: "Slack notices" })).toBeTruthy();
    expect(window.location.hash).toBe("#/connectors");
    expect(api.sent("GET /v1/connectors")).toHaveLength(1);
    expect(putAway(element("#domainSidebar"))).toBe(true);
    expect(screen.getByRole("button", { name: "Slack notices" }).getAttribute("aria-current")).toBe("page");

    await user.click(screen.getByRole("button", { name: "Chat" }));

    expect(putAway(element("#domainSidebar"))).toBe(false);
    expect(element("#input").value).toBe("a half-typed question");
    expect(screen.queryByRole("heading", { name: "Slack notices" })).toBeNull();
  });

  it("offers the payment controls only where the finance agent is enabled, and opens them from the navigation", async () => {
    const without = start();
    await screen.findByRole("option", { name: "General Assistant" });
    expect(without.container.querySelector("#nav-controls")).toBeNull();
    cleanup();

    const { api, user, element } = start({
      "GET /v1/runtime": () => json({ ...card, agents: [agent("finance", "Finance / Payment control")] }),
      "GET /v1/finance/overview": () => json({ generated_at: "2026-12-15T09:00:00Z", holds: [], last_run: null, bank_check: null }),
    });
    await user.click(await screen.findByRole("button", { name: "Controls" }));

    expect(await screen.findByRole("heading", { name: "Payment controls" })).toBeTruthy();
    expect(window.location.hash).toBe("#/controls");
    expect(api.sent("GET /v1/finance/overview")).toHaveLength(1);
    expect(putAway(element("#domainSidebar"))).toBe(true);
  });

  it("opens on Slack notices when the address says so, and reads nothing of it for a signed-out person", async () => {
    identityMode();
    window.location.hash = "#/connectors";
    const { api } = start();

    expect(await screen.findByText(/Sign in to see and change/)).toBeTruthy();
    expect(api.sent("GET /v1/connectors")).toHaveLength(0);
  });
});


describe("finding the way (CHANNEL_PATTERNS.md 221)", () => {
  const listed = [
    { ...session, thread_id: "a", title: "Hợp đồng thuê văn phòng" },
    { ...session, thread_id: "b", title: "Password reset", domain: "support" },
    { ...run("sysrun:1", "mail-incident-report · a1", [], false), mail_subject: "Checkout API returning 502" },
  ];

  it("searches the titles of every domain at once, without case or accents, and says when nothing matches", async () => {
    const { user, element, container } = start({ "GET /chat/sessions": () => json(listed) });
    await screen.findByRole("button", { name: "Hợp đồng thuê văn phòng" });
    const found = () => [...container.querySelectorAll(".session-item, .system-run-item")].map((node) => node.getAttribute("title")?.split(" (")[0]);
    const search = async (words: string, box = "#conversationSearch") => {
      await user.clear(element(box));
      await user.type(element(box), words);
    };
    await search("van HOP dong");
    expect(found()).toEqual(["Hợp đồng thuê văn phòng"]);
    await search("password");
    expect(found()).toEqual(["Password reset"]);
    // In another domain, whose list is folded until something in it is looked for.
    expect((container.querySelector(".other-domain") as HTMLDetailsElement).open).toBe(true);
    await search("nothing like it");
    expect(container.querySelector(".search-empty")?.textContent).toContain("nothing like it");
    await user.clear(element("#conversationSearch"));
    // The person's own: what a pipeline started is on its page, with a search of its own.
    expect(found()).toHaveLength(2);
    expect((container.querySelector(".other-domain") as HTMLDetailsElement).open).toBe(false);
    await user.click(element("#nav-runs"));
    const runs = () => [...container.querySelectorAll(".system-run-item")].map((node) => node.getAttribute("title")?.split(" (")[0]);
    await search("checkout", "#runSearch");
    expect(runs()).toEqual(["Checkout API returning 502"]);
    await search("password", "#runSearch");
    expect(runs()).toEqual([]);
    expect(container.querySelector("#systemRuns .search-empty")?.textContent).toContain("password");
  });

  it("goes back from a run to the conversation the person had open before it, in its own domain", async () => {
    const { user, element } = start({
      "GET /chat/sessions": () => json([session, { ...run("sysrun:o", "mail-incident-report · o1", [], false), domain: "support" }]),
      "GET /chat/sessions/t-old/messages": () => json([message(0, "user", "an old question")]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
      "GET /chat/sessions/sysrun%3Ao/messages": () => json([message(0, "user", "the run's words")]),
      "GET /chat/sessions/sysrun%3Ao/pending_approval": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: "An older chat" }));
    await screen.findByText("an old question");
    await user.click(element("#nav-runs"));
    await user.click(await screen.findByRole("button", { name: /Incident report.*o1/ }));
    await screen.findByText("the run's words");
    expect(element("#domainSelect").value).toBe("support");
    await user.click(element("#nav-chat"));
    expect(await screen.findByText("an old question")).toBeTruthy();
    expect(element("#domainSelect").value).toBe("ecorp");
    expect(element("#nav-chat").getAttribute("aria-current")).toBe("page");
    expect(putAway(element("#domainSidebar"))).toBe(false);
  });

  it("shows the runs in the page's own place on a phone, and one of them in theirs, with a way back", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
    window.location.hash = "#/runs";
    const { user, element, container } = start({
      "GET /chat/sessions": () => json([run("sysrun:o", "mail-incident-report · o1", [], false)]),
      "GET /chat/sessions/sysrun%3Ao/messages": () => json([message(0, "user", "the run's words")]),
      "GET /chat/sessions/sysrun%3Ao/pending_approval": () => json(null),
    });
    await user.click(await screen.findByRole("button", { name: /Incident report.*o1/ }));
    await screen.findByText("the run's words");
    expect(container.querySelector("#systemRuns")).toBeNull();
    await user.click(element("#backToRuns"));
    expect(element("main #systemRuns .system-run-item").getAttribute("aria-current")).toBeNull();
    expect(element("#pageTitle").textContent).toBe("System runs");
  });

  it("has the bell at the end of the bar above every page, with what is new beside it, and closes it on Escape and on a click outside", async () => {
    const notices = [{ id: 5, domain: "support", channel: "support-escalations", severity: "info", text: "Ticket 7 escalated", thread_id: null, created_at: "2026-01-01T00:00:00Z" }];
    const { user, element, container } = start({ "GET /v1/notices": () => json({ notices }) });
    await waitFor(() => expect(element("#noticesButton").getAttribute("aria-label")).toBe("Notices, 1 new"));
    expect(element("#noticesButton .notices-count").className).not.toContain("absolute");
    for (const page of ["#nav-needs-you", "#nav-apps", "#nav-connectors", "#nav-chat"]) {
      await user.click(element(page));
      expect(element("main > header").lastElementChild?.querySelector("#noticesButton")).not.toBeNull();
    }
    await user.click(element("#noticesButton"));
    expect(element("#notices").textContent).toContain("Ticket 7 escalated");
    await user.keyboard("{Escape}");
    expect(container.querySelector("#notices")).toBeNull();
    await user.click(element("#noticesButton"));
    await user.click(element("#input"));
    expect(container.querySelector("#notices")).toBeNull();
    // Reading them is not marking them seen.
    expect(element("#noticesButton .notices-count").textContent).toBe("1");
  });

  it("says what the agent is for beside its name, with every question to try, also in the middle of a conversation", async () => {
    const { api, user, element, container } = start({ "POST /chat/stream/queued": () => sse({ type: "token", content: "ok" }, { type: "done" }) });
    await screen.findByRole("option", { name: "General Assistant" });
    await user.type(element("#input"), "hi{Enter}");
    await waitFor(() => expect(useChat.getState().turn).toBeNull());
    await user.click(element("#agentInfo"));
    expect(element(".agent-description").textContent).toBe("What General Assistant does. And more about it.");
    const questions = [...container.querySelectorAll<HTMLElement>("#suggestedQuestions .suggested-question")];
    expect(questions.length).toBeGreaterThan(4);
    await user.click(questions[0] as HTMLElement);
    expect(container.querySelector(".agent-description")).toBeNull();
    await waitFor(() => expect(api.sent("POST /chat/stream/queued")).toHaveLength(2));
  });

  it("names the open conversation above it, and goes back to any question asked in it", async () => {
    const { user, element, container } = start({
      "GET /chat/sessions/t-old/messages": () => json([message(0, "user", "first question"), message(1, "assistant", "one"), message(2, "user", "second question"), message(3, "assistant", "two")]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
    });
    expect(element("#conversationTitle").textContent).toBe("New conversation");
    expect(container.querySelector("#outlineButton")).toBeNull();
    await user.click(await screen.findByRole("button", { name: "An older chat" }));
    await screen.findByText("second question");
    expect(element("#conversationTitle").textContent).toBe("An older chat");
    const box = element("#messages") as unknown as HTMLDivElement;
    Object.defineProperty(screen.getByText("first question"), "offsetTop", { value: 108 });
    Object.defineProperty(box, "scrollHeight", { value: 900 });
    await user.click(element("#outlineButton"));
    expect([...container.querySelectorAll("#outline .outline-item")].map((node) => node.textContent)).toEqual(["first question", "second question", "Go to the newest message"]);
    await user.click(screen.getByRole("button", { name: "first question" }));
    expect(box.scrollTop).toBe(100);
    expect(container.querySelector("#outline")).toBeNull();
    await user.click(element("#outlineButton"));
    await user.click(screen.getByRole("button", { name: "Go to the newest message" }));
    expect(box.scrollTop).toBe(900);
  });

  it("folds the navigation to icons that keep their names and counts, puts the conversations away, and remembers both", async () => {
    const { user, element } = start({ "GET /chat/approvals": () => json([{ thread_id: "t-wait", session_title: "VPN down", domain: "support", approval_id: "apr_7", items: [], resumable: true }]) });
    await waitFor(() => expect(element("#nav-needs-you .needs-you-count")?.textContent).toBe("1"));
    await user.click(element("#navToggle"));
    expect(element("#side").dataset["folded"]).toBe("true");
    expect(screen.getByRole("button", { name: /^Needs you/ }).title).toContain("Needs you");
    expect(element("#nav-needs-you .needs-you-count")?.textContent).toBe("1");
    // Under its icon, never over it: "10" hid the bell.
    expect(element("#nav-needs-you .needs-you-count").className).not.toContain("absolute");
    await user.click(element("#conversationsToggle"));
    expect(putAway(element("#domainSidebar"))).toBe(true);
    // Its button for a new one goes with it, so the bar above the conversation has one.
    expect(putAway(screen.getByRole("button", { name: "Start a new conversation" }))).toBe(false);
    vi.resetModules();
    const { useLayout: reloaded } = await import("./layout");
    expect(reloaded.getState()).toMatchObject({ folded: true, conversationsHidden: true, drawer: false });
  });

  it("opens the drawer over an inert page, and closes it on Escape, on a page and on a conversation chosen in it", async () => {
    const { user, element, container } = start({
      "GET /chat/sessions/t-old/messages": () => json([message(0, "user", "an old question")]),
      "GET /chat/sessions/t-old/pending_approval": () => json(null),
    });
    const main = container.querySelector("main") as HTMLElement;
    const open = async () => {
      await user.click(element("#menuButton"));
      expect(element("#side").className).toContain("phone:flex");
      expect(main.hasAttribute("inert")).toBe(true);
      expect(document.activeElement?.id).toBe("side");
    };
    const closed = () => {
      expect(element("#side").className).toContain("phone:hidden");
      expect(main.hasAttribute("inert")).toBe(false);
    };
    await open();
    await user.keyboard("{Escape}");
    closed();
    expect(document.activeElement?.id).toBe("menuButton");
    await open();
    await user.click(element("#nav-connectors"));
    closed();
    // A conversation chosen from another page's drawer shows the chat.
    await open();
    await user.click(await screen.findByRole("button", { name: "An older chat" }));
    closed();
    expect(window.location.hash).toBe("");
    expect(await screen.findByText("an old question")).toBeTruthy();
  });

  it("asks one of the questions to try from the message box's row, in the middle of a conversation", async () => {
    const { api, user, element, container } = start({ "POST /chat/stream/queued": () => sse({ type: "token", content: "ok" }, { type: "done" }) });
    const offered = [...container.querySelectorAll(".empty-conversation .suggested-question")];
    expect(offered).toHaveLength(4);
    // With what each is meant to exercise, here as in the full list.
    expect(offered.some((node) => /tool/.test(node.querySelector("span")?.textContent ?? ""))).toBe(true);
    await user.type(element("#input"), "hi{Enter}");
    await waitFor(() => expect(useChat.getState().turn).toBeNull());
    expect(container.querySelector(".empty-conversation")).toBeNull();
    await user.click(element("#tryAsking"));
    const last = [...container.querySelectorAll<HTMLElement>("#suggestedQuestions .suggested-question")].at(-1) as HTMLElement;
    await user.click(last);
    expect(container.querySelector("#suggestedQuestions")).toBeNull();
    await waitFor(() => expect(api.sent("POST /chat/stream/queued")).toHaveLength(2));
    const sent = api.sent("POST /chat/stream/queued")[1]?.body as { message: string } | undefined;
    expect(last.textContent).toContain(sent?.message);
  });

  it("keeps the image behind one button, and shows an address that will be sent before it is", async () => {
    const { api, user, element, container } = start({ "POST /chat/stream/queued": () => sse({ type: "done" }) });
    expect(container.querySelector("#imageUrl")).toBeNull();
    await user.click(element("#attachButton"));
    // Enter in the address closes the pop-up; it does not send the message.
    await user.type(element("#imageUrl"), "https://pictures.example/a.png{Enter}");
    expect(container.querySelector("#imageUrl")).toBeNull();
    expect(api.sent("POST /chat/stream/queued")).toHaveLength(0);
    expect(element("#imagePreview").textContent).toContain("https://pictures.example/a.png");
    // Said, not fetched.
    expect(container.querySelector("#imagePreview img")).toBeNull();
    await user.type(element("#input"), "what is this{Enter}");
    await waitFor(() => expect(api.sent("POST /chat/stream/queued")[0]?.body).toMatchObject({ images: ["https://pictures.example/a.png"] }));
  });
});

const knowledgeOf = (can_edit: boolean, reads_documents: boolean, ...listed: object[]) => ({ "GET /v1/knowledge/pages": () => json({ can_edit, reads_documents, pages: listed }) });
const answerFromAPage = () => sse({ type: "token", content: "At most 220 dollars." }, { type: "citations", items: [{ marker: "[1]", doc_id: "page:p1", title: "Business travel", text: "", score: 1, page_id: "p1" }], ungrounded_claims_count: 0 }, { type: "done" });

describe("the knowledge pages in the shell", () => {
  const travel = { id: "p1", title: "Business travel", domains: null, published_version: 1, waiting: 2, gone: 1, conflicts: 0 };

  it("are not offered where nobody turned them on, nor to a reader with nothing to read", async () => {
    const first = start();
    await waitFor(() => expect(first.api.sent("GET /v1/knowledge/pages")).toHaveLength(1));
    expect(first.element("#nav-knowledge")).toBeNull();
    cleanup();
    const second = start(knowledgeOf(false, true));
    await waitFor(() => expect(second.api.sent("GET /v1/knowledge/pages")).toHaveLength(1));
    expect(second.element("#nav-knowledge")).toBeNull();
  });

  it("count for an editor what waits, and open on their own address", async () => {
    const { user, element } = start(knowledgeOf(true, true, travel));
    await waitFor(() => expect(element("#nav-knowledge .knowledge-count").textContent).toBe("3"));
    await user.click(element("#nav-knowledge"));
    expect(element("#pageTitle").textContent).toBe("Knowledge pages");
    expect(element("#knowledge .knowledge-item").textContent).toContain("Business travel");
  });

  it("are where an answer's source leads, and an editor may draft from the conversation once it has ended", async () => {
    const { user, element } = start({ ...knowledgeOf(true, true, travel), "POST /chat/stream/queued": answerFromAPage });
    await waitFor(() => expect(element("#nav-knowledge")).not.toBeNull());
    expect(element("#draftKnowledge"), "nothing has been said yet").toBeNull();
    await user.type(element("#input"), "what may a hotel cost?{Enter}");
    await waitFor(() => expect(element(".citation-item a").getAttribute("href")).toBe("#/knowledge/pages/p1"));
    await waitFor(() => expect(element("#draftKnowledge")).not.toBeNull());
    expect(element("#draftKnowledge").getAttribute("href")).toBe(`#/knowledge/drafts/${useChat.getState().threadId}`);
  });

  it("offer a reader no draft", async () => {
    const { user, element } = start({ ...knowledgeOf(false, true, travel), "POST /chat/stream/queued": answerFromAPage });
    await user.type(element("#input"), "what may a hotel cost?{Enter}");
    await waitFor(() => expect(element(".citation-item a")).not.toBeNull());
    expect(element("#draftKnowledge")).toBeNull();
  });
});
