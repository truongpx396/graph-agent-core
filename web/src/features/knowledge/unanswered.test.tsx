// The Unanswered questions page, as a knowledge editor uses it, against a fake API.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { UnansweredPage } from "./UnansweredPage";

afterEach(() => vi.unstubAllGlobals());

const question = (overrides: object = {}) => ({
  domain: "support",
  question: "Do refunds include shipping?",
  also_asked: ["is shipping refunded"],
  searched_for: "refund shipping",
  reason: "incomplete",
  times: 7,
  people: 4,
  last_asked: "2026-12-30T09:00:00.123456Z",
  keys: ["include refund shipping", "refunded shipping"],
  ...overrides,
});
const once = question({ question: "Do you open on Sunday?", also_asked: [], searched_for: null, reason: "nothing_found", times: 1, people: 1, keys: ["open sunday"] });

function show(routes: Parameters<typeof fakeApi>[0]) {
  const api = fakeApi(routes);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <UnansweredPage enabled names={{ support: "Support Copilot" }} />
    </QueryClientProvider>,
  );
  return { api, user: userEvent.setup(), items: () => [...view.container.querySelectorAll(".unanswered-item")].map((item) => item.textContent ?? "") };
}

describe("the Unanswered questions page", () => {
  it("says how often each was asked and by how many, for which agent, why it went unanswered and its other wordings", async () => {
    const { items } = show({ "GET /v1/unanswered-questions": () => json({ can_read: true, questions: [question(), once] }) });

    await waitFor(() => expect(items()).toHaveLength(2));
    const [first, second] = items();
    for (const words of ["7×", "Do refunds include shipping?", "Asked 7 times by 4 people", "Support Copilot", "Document lacks this", "searched for “refund shipping”", "is shipping refunded"]) expect(first).toContain(words);
    expect(second).toContain("Asked 1 time by 1 person");
    expect(second).toContain("No document found");
    expect(second).not.toContain("Also asked as");
  });

  it("takes a question off the list with every wording and up to when it was read, and puts it back on Undo", async () => {
    let open = [question(), once];
    const { api, user, items } = show({
      "GET /v1/unanswered-questions": () => json({ can_read: true, questions: open }),
      "POST /v1/unanswered-questions/settle": () => {
        open = open.length === 2 ? [once] : [question(), once];
        return json({ changed: 7 });
      },
    });
    await user.click(await screen.findByRole("button", { name: "Done: Do refunds include shipping?" }));

    await waitFor(() => expect(items()).toHaveLength(1));
    const body = { domain: "support", keys: ["include refund shipping", "refunded shipping"], until: "2026-12-30T09:00:00.123456Z" };
    expect(api.sent("POST /v1/unanswered-questions/settle").map((call) => call.body)).toEqual([{ ...body, settled: true }]);

    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(items()).toHaveLength(2));
    expect(api.sent("POST /v1/unanswered-questions/settle").at(-1)?.body).toEqual({ ...body, settled: false });
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("keeps the question and says why when it could not be taken off", async () => {
    const { user, items } = show({
      "GET /v1/unanswered-questions": () => json({ can_read: true, questions: [once] }),
      "POST /v1/unanswered-questions/settle": () => json({ detail: "Only a knowledge-base editor may change the knowledge base." }, 403),
    });
    await user.click(await screen.findByRole("button", { name: /^Done/ }));

    expect(await screen.findByText(/Couldn't change the list/)).toBeTruthy();
    expect(items()).toHaveLength(1);
  });

  it("tells an empty list, a list that is not this person's and one that did not load apart", async () => {
    show({ "GET /v1/unanswered-questions": () => json({ can_read: true, questions: [] }) });
    expect(await screen.findByText(/No open questions/)).toBeTruthy();
    show({ "GET /v1/unanswered-questions": () => json({ can_read: false, questions: [] }) });
    expect(await screen.findByText(/for the people who maintain the documents/)).toBeTruthy();
    show({ "GET /v1/unanswered-questions": () => json({}, 500) });
    expect(await screen.findByText(/Couldn't load the questions/)).toBeTruthy();
  });
});
