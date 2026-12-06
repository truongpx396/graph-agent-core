// A browser notification is for a NEW approval, and only while the tab is hidden.
import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { WaitingApproval } from "@/shared/api";
import { useNotifications } from "./notify";

const waiting = (id: string): WaitingApproval => ({
  thread_id: `t-${id}`, session_title: "VPN down", domain: "support", approval_id: id, resumable: true, shared: false,
  items: [{ call_id: "c", tier: "mutating", title: `Do ${id}`, effect: "Writes a secret word", reversible: false }],
});

function browser(hidden: boolean, permission: NotificationPermission = "granted") {
  const shown: { title: string; body: string | undefined }[] = [];
  vi.stubGlobal(
    "Notification",
    class {
      static permission = permission;
      constructor(title: string, options?: NotificationOptions) {
        shown.push({ title, body: options?.body });
      }
      addEventListener() {}
    },
  );
  vi.spyOn(document, "hidden", "get").mockReturnValue(hidden);
  return shown;
}

const look = (first: WaitingApproval[] | undefined, next: WaitingApproval[]) => {
  const view = renderHook(({ list }) => useNotifications(list), { initialProps: { list: first } });
  view.rerender({ list: next });
};

describe("a notification", () => {
  afterEach(() => void vi.restoreAllMocks());

  it("is shown for a new approval while the tab is hidden, by its title and not its effect", () => {
    const shown = browser(true);
    look([waiting("a")], [waiting("a"), waiting("b")]);
    expect(shown).toEqual([{ title: "Waiting for your approval", body: "Do b" }]);
  });

  it("is not shown for what is on screen, nor for what was already waiting at the first look", () => {
    const visible = browser(false);
    look([], [waiting("a")]);
    expect(visible).toEqual([]);
    const hidden = browser(true);
    look(undefined, [waiting("a")]);
    expect(hidden).toEqual([]);
  });

  it("is not shown without permission", () => {
    const shown = browser(true, "default");
    look([], [waiting("a")]);
    expect(shown).toEqual([]);
  });
});
