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
});
