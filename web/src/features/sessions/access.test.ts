// What a list row lets the person do in the conversation it opens (specs/031). The server decides; a row that does not say is the person's own.
import { describe, expect, it } from "vitest";
import { accessOf } from "./openSession";

describe("what a row says the person may do", () => {
  it("is everything for their own conversation", () => {
    expect(accessOf({ shared: false, can_send: true, can_approve: true })).toBeNull();
    expect(accessOf({})).toBeNull();
  });

  it("follows the team's rule for another person's", () => {
    expect(accessOf({ shared: true, can_send: false, can_approve: false })).toEqual({ canSend: false, canApprove: false });
    expect(accessOf({ shared: true, can_send: true, can_approve: false })).toEqual({ canSend: true, canApprove: false });
  });

  it("is read-only when a shared row does not say, never more than it was given", () => {
    expect(accessOf({ shared: true })).toEqual({ canSend: false, canApprove: false });
  });
});
