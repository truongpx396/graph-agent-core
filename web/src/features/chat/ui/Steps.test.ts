// How far a playbook has got, over all its steps, and how much of that a tool shows (specs/037; docs/CHANNEL_PATTERNS.md 176).
import { describe, expect, it } from "vitest";
import type { PlaybookProgress, PlaybookStep } from "@/shared/api";
import { passedJudgment, progressCounts, progressWords } from "./Steps";

const board = (phase: PlaybookProgress["phase"], ...statuses: PlaybookStep["status"][]) => ({
  phase,
  steps: statuses.map((status, at) => ({ title: `step ${at + 1}`, status, tools: [], calls: [] })),
});

// The incident the board was drawn from: read, (judge), count, delegate, a write waiting for an approver, (a rule).
const waiting = board("waiting", "done", "untracked", "done", "done", "waiting", "untracked");

describe("a judgment step", () => {
  it("is passed once a later step ran, and not before: the step before the first tool is open", () => {
    expect([...passedJudgment(waiting)]).toEqual([1]);
    expect([...passedJudgment(board("running", "untracked", "todo", "todo"))]).toEqual([]);
    expect([...passedJudgment(board("running", "done", "untracked", "todo"))]).toEqual([]);
  });

  it("is passed at the end even when it is the last step, because the run finished", () => {
    expect([...passedJudgment(board("ended", "done", "untracked"))]).toEqual([1]);
  });

  it("is not passed by a run that stopped before it, or that is only waiting for an approver", () => {
    expect([...passedJudgment(board("stopped", "done", "skipped", "untracked"))]).toEqual([]);
    expect([...passedJudgment(board("waiting", "done", "waiting", "untracked"))]).toEqual([]);
  });
});

describe("the count", () => {
  it("is over every step the playbook lists, and says how much of it a tool verified", () => {
    expect(progressCounts(waiting)).toEqual({ verified: 3, judged: 1, done: 4, total: 6, hasJudgment: true });
    expect(progressWords(waiting)).toBe("4 of 6 steps done · 3 verified by a tool, 1 judgment, unverified");
  });

  it("reads 6 of 6 only when the run ended, and still says four were verified and two were not", () => {
    const ended = board("ended", "done", "untracked", "done", "done", "done", "untracked");

    expect(progressCounts(ended).done).toBe(6);
    expect(progressWords(ended)).toBe("6 of 6 steps done · 4 verified by a tool, 2 judgment, unverified");
  });

  it("has nothing to qualify when every step names a tool", () => {
    expect(progressWords(board("running", "done", "todo", "todo"))).toBe("1 of 3 steps done");
  });

  it("does not count a step that was declined, skipped or is waiting as done", () => {
    expect(progressCounts(board("ended", "done", "declined", "skipped", "waiting")).done).toBe(1);
  });
});
