import { describe, expect, it } from "vitest";
import { keyed, noticeView } from "./noticeText";
import { isSystemRun, subjectsByReference, titleParts } from "./runTitle";

const REF = "mpbd9b88297cf29dcdc66f2164b416a9";
const joined = (parts: { text: string }[]) => parts.map((part) => part.text).join("");
const runOf = (thread_id: string, title: string, mail_subject?: string | null) => ({ thread_id, title, mail_subject, system_run: true }) as never;

describe("noticeView: the three notices about a team run", () => {
  it("reads a run that waits for an approver as its playbook and reference, with the standing invitation marked as routine", () => {
    const text = `A team run is waiting for an approver in ops: mail-incident-report · ${REF}. Open it in the web client, under Needs you, to read what it wants to do and answer.`;
    const view = noticeView(text);

    expect(view.run).toEqual({
      headline: "Waiting for an approver",
      domain: "ops",
      playbook: "mail-incident-report",
      reference: REF,
      detail: "Open it in the web client, under Needs you, to read what it wants to do and answer.",
      routine: true,
    });
    expect(view.reference).toBe(REF);
  });

  it("reads a run that stopped with why it stopped, and keeps what the notice says to do next", () => {
    const view = noticeView(`A team run stopped before it finished in support: mail-customer-complaint · m1.a (timed out). Nothing more happens on its own: an approver can open it and send a message to continue it.`);

    expect(view.run).toMatchObject({ headline: "Stopped before it finished (timed out)", domain: "support", playbook: "mail-customer-complaint", reference: "m1.a", routine: false });
    expect(view.run?.detail).toContain("send a message to continue it");
  });

  it("reads a run nobody answered in time as cancelled, and says nothing was approved", () => {
    const view = noticeView(`A team run in sales was cancelled: nobody answered it in time (mail-inbound-lead · m9). Nothing was approved. Its item was not processed.`);

    expect(view.run).toMatchObject({ headline: "Cancelled: nobody answered it in time", domain: "sales", playbook: "mail-inbound-lead", reference: "m9", routine: false });
    expect(view.run?.detail).toBe("Nothing was approved. Its item was not processed.");
  });

  it("does not take the sentence's own full stop for part of the reference", () => {
    expect(noticeView("A team run is waiting for an approver in ops: mail-incident-report · m1. Open it.").run?.reference).toBe("m1");
  });

  it("shows a wording it does not know whole, as a plain notice", () => {
    const view = noticeView("A team run is waiting somewhere: not our wording");

    expect(view.run).toBeNull();
    expect(joined(view.parts)).toBe("A team run is waiting somewhere: not our wording");
  });
});

describe("noticeView: any other notice", () => {
  it("never changes a word: the parts put back together are the text", () => {
    for (const notice of [
      "Held back: auth_failed from evil.example",
      "Team mailbox: 7 new; started 2 in ops, 2 in sales, 1 in support; 2 not placed.",
      "[ecorp] Ticket #89 escalated by lead (f5d13509): Customer is requesting a refund / transaction reversal.",
      `Urgent outage report received from Northwind Retail (ref ${REF}): Checkout API returning 502 since 09:10 UTC.`,
      "no colon, nothing to pick out",
      "",
    ]) {
      expect(joined(noticeView(notice).parts)).toBe(notice);
    }
  });

  it("makes what it is the strong lead, and the rest plain", () => {
    expect(noticeView("Held back: auth_failed from evil.example").parts).toEqual([
      { kind: "strong", text: "Held back" },
      { kind: "text", text: ": " },
      { kind: "text", text: "auth_failed from evil.example" },
    ]);
  });

  it("marks a ticket, the tag of its domain and a reference, and hands back the reference for its subject", () => {
    const ticket = noticeView("[ecorp] Ticket #89 escalated by lead (f5d13509): Customer wants a refund.");
    expect(ticket.parts[0]).toEqual({ kind: "muted", text: "[ecorp] " });
    expect(ticket.parts.filter((part) => part.kind === "strong").map((part) => part.text)).toContain("Ticket #89");
    expect(ticket.reference).toBeNull();

    const post = noticeView(`Urgent outage report received from Northwind Retail (ref ${REF}): Checkout API returning 502.`);
    expect(post.parts.find((part) => part.kind === "code")?.text).toBe(REF);
    expect(post.reference).toBe(REF);
  });
});

describe("a system run's title", () => {
  it("splits playbook and reference, and shows any other title whole", () => {
    expect(titleParts(`mail-incident-report · ${REF}`)).toEqual({ name: "mail-incident-report", reference: REF });
    expect(titleParts("Why is my invoice late?")).toEqual({ name: "Why is my invoice late?", reference: null });
  });

  it("is a run only when its thread id is one the system-run route derives", () => {
    expect(isSystemRun("sysrun:abc")).toBe(true);
    expect(isSystemRun("abc")).toBe(false);
  });

  it("joins a reference to the subject of its mail, from the runs that have one", () => {
    const found = subjectsByReference([
      runOf("sysrun:a", `p · ${REF}`, "Checkout is down"),
      runOf("sysrun:b", "p · other", null),
      runOf("sysrun:c", "p · third"),
      { thread_id: "x", title: `p · ${REF}`, mail_subject: "Not a run", system_run: false } as never,
    ]);

    expect([...found]).toEqual([[REF, "Checkout is down"]]);
  });
});

describe("keyed", () => {
  it("gives each part the offset it starts at, so no two share a key", () => {
    const parts = noticeView(`Held back: auth_failed (ref ${REF}) twice (ref ${REF})`).parts;
    const keys = keyed(parts).map(({ key }) => key);

    expect(new Set(keys).size).toBe(keys.length);
    expect(keys[0]).toBe(0);
  });
});
