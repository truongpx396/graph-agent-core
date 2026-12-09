import { describe, expect, it } from "vitest";
import { isCritical, tagsOf } from "@/features/chat";
import { ago } from "./ago";
import { parseLink } from "./link";

describe("a run's tags", () => {
  it("put the serious ones first and say nothing for a routine one", () => {
    expect(tagsOf(["has_attachment", "urgent", "suspected_attack", "routine"]).map((tag) => tag.text)).toEqual(["Suspected attack", "Urgent", "Attachment"]);
    expect(tagsOf(["routine"])).toEqual([]);
    expect(tagsOf(undefined)).toEqual([]);
  });

  it("show a label this build does not know in its own words, since the vocabulary only grows", () => {
    expect(tagsOf(["new_kind"])).toEqual([{ text: "new kind", tone: "plain", hint: "new_kind" }]);
  });

  it("say what each means on hover", () => {
    expect(tagsOf(["suspected_attack"])[0]?.hint).toContain("hostile");
  });

  it("call a suspected attack critical and nothing else", () => {
    expect(isCritical(["suspected_attack"])).toBe(true);
    expect(isCritical(["urgent", "needs_reply"])).toBe(false);
  });
});

describe("a conversation's address", () => {
  it("is read back as the server writes it", () => {
    expect(parseLink("#/c/support/sysrun:abc")).toEqual({ domain: "support", threadId: "sysrun:abc" });
    expect(parseLink("#/c/support/sysrun%3Aabc")).toEqual({ domain: "support", threadId: "sysrun:abc" });
  });

  it("is nothing for any other fragment", () => {
    expect(parseLink("#/connectors")).toBeNull();
    expect(parseLink("")).toBeNull();
    expect(parseLink("#/c/support/")).toBeNull();
    expect(parseLink("#/c/support/%E0%A4%A")).toBeNull();
  });
});

describe("how long ago", () => {
  const now = Date.parse("2026-12-08T12:00:00Z");
  it("reads at a glance", () => {
    expect(ago("2026-12-08T11:59:40Z", now)).toBe("just now");
    expect(ago("2026-12-08T11:55:00Z", now)).toBe("5 min ago");
    expect(ago("2026-12-08T09:00:00Z", now)).toBe("3 h ago");
    expect(ago("2026-12-06T12:00:00Z", now)).toBe("2 d ago");
    expect(ago("not a time", now)).toBe("");
  });
});
