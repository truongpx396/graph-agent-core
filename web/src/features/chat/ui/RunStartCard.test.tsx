// A system run's opening as parts a person reads at a glance, and the sentence kept for a server that sends none (specs/034, Part 5).
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { replayedEntry } from "../model/entry";
import { RunStartCard } from "./RunStartCard";

const SENTENCE = "Started by the deployment's pipeline, not a person: the mail-customer-complaint playbook for item mp39. Flagged: needs reply.";
const start = { playbook: "mail-customer-complaint", reference: "mp3905121eed056fc910ec0fbcc854ae", labels: ["needs_reply"] };

describe("a system run's opening", () => {
  it("names the playbook and the item as parts, and the flags as tags, instead of one sentence", () => {
    const { container } = render(<RunStartCard text={SENTENCE} start={start} />);

    expect(screen.getByText("mail-customer-complaint").className).toContain("run-start-playbook");
    expect(screen.getByText("mp3905121eed056fc910ec0fbcc854ae").tagName).toBe("CODE");
    expect(screen.getByText("Needs reply").getAttribute("data-tone")).toBe("plain");
    expect(container.textContent).not.toContain("Started by the deployment's pipeline"); // the sentence is not said twice
    expect(container.textContent).toContain("Started by the pipeline");
  });

  it("puts what calls for attention first, in its own tone", () => {
    render(<RunStartCard text={SENTENCE} start={{ ...start, labels: ["has_attachment", "suspected_attack", "urgent"] }} />);

    const tags = [...document.querySelectorAll(".run-tag")];
    expect(tags.map((tag) => [tag.textContent, tag.getAttribute("data-tone")])).toEqual([
      ["Suspected attack", "danger"],
      ["Urgent", "warning"],
      ["Attachment", "plain"],
    ]);
  });

  it("has no Flagged row when nothing is flagged, and none for a routine one", () => {
    render(<RunStartCard text={SENTENCE} start={{ ...start, labels: ["routine"] }} />);

    expect(screen.queryByText("Flagged")).toBeNull();
  });

  it("shows the sentence as it was when the server sent no parts", () => {
    const { container } = render(<RunStartCard text={SENTENCE} start={undefined} />);

    expect(container.textContent).toContain(SENTENCE);
    expect(screen.queryByText("Playbook")).toBeNull();
  });

  it("is what a replayed system-run line carries, with the parts", () => {
    const entry = replayedEntry({ index: 0, role: "system", text: SENTENCE, origin: "system_run", start });

    expect(entry).toMatchObject({ kind: "system", origin: "system_run", start });
    expect(replayedEntry({ index: 0, role: "system", text: SENTENCE, origin: "system_run" })).not.toHaveProperty("start");
  });
  it("names the mail the run is about, as text, and says the sender wrote it", () => {
    const mail = { subject: "Checkout is down <b>for everyone</b>", sender: "ann@customer.com", received_at: "2026-12-10T09:53:00Z" };
    const { container } = render(<RunStartCard text={SENTENCE} start={{ ...start, mail }} />);

    expect(container.querySelector(".run-start-subject")?.textContent).toBe("Checkout is down <b>for everyone</b>");
    expect(container.querySelector(".run-start-subject b")).toBeNull(); // markup the sender wrote is text, never elements
    expect(container.querySelector(".run-start-sender")?.textContent).toContain("ann@customer.com");
    expect(container.textContent).toContain("Written by the sender, not by us.");
    expect(screen.getByText("mp3905121eed056fc910ec0fbcc854ae").tagName).toBe("CODE"); // the item id stays, for finding it
  });

  it("shows no mail row when the server sent none, and copes with a mail that has no subject, sender or date", () => {
    const { container, rerender } = render(<RunStartCard text={SENTENCE} start={start} />);
    expect(container.querySelector(".run-start-mail")).toBeNull();

    rerender(<RunStartCard text={SENTENCE} start={{ ...start, mail: { subject: "", sender: "" } }} />);
    expect(container.querySelector(".run-start-subject")?.textContent).toBe("(no subject)");
    expect(container.querySelector(".run-start-sender")?.textContent).toBe("from an unknown sender");

    rerender(<RunStartCard text={SENTENCE} start={{ ...start, mail: { subject: "s", sender: "a@b.c", received_at: "not a date" } }} />);
    expect(container.querySelector(".run-start-sender")?.textContent).toBe("from a@b.c");
  });

  describe("the run's trace", () => {
    const TRACE = "23ebba5b149f3f95e9d3183e713d24fe";

    it("is at the bottom of the card, as an id to copy and a link to open when the server gave one", async () => {
      const written: string[] = [];
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: (text: string) => (written.push(text), Promise.resolve()) } });
      const { container } = render(<RunStartCard text={SENTENCE} start={{ ...start, trace_id: TRACE, trace_url: `http://localhost:3000/trace/${TRACE}` }} />);

      const trace = container.querySelector(".run-start-trace") as HTMLElement;
      expect(trace.querySelector(".run-start-trace-id")?.textContent).toBe(TRACE);
      expect(trace.parentElement?.lastElementChild).toBe(trace); // the last thing on the card
      const link = screen.getByRole("link", { name: "Open in Langfuse" });
      expect(link.getAttribute("href")).toBe(`http://localhost:3000/trace/${TRACE}`);
      expect(link.getAttribute("rel")).toContain("noreferrer");
      screen.getByRole("button", { name: "Copy" }).click();
      expect(written).toEqual([TRACE]);
      expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
    });

    it("is the id alone when there is no link, and nothing at all when the run was not traced", () => {
      const { container, rerender } = render(<RunStartCard text={SENTENCE} start={{ ...start, trace_id: TRACE }} />);
      expect(container.querySelector(".run-start-trace-id")?.textContent).toBe(TRACE);
      expect(screen.queryByRole("link", { name: "Open in Langfuse" })).toBeNull();

      rerender(<RunStartCard text={SENTENCE} start={start} />);
      expect(container.querySelector(".run-start-trace")).toBeNull();
    });
  });
});
