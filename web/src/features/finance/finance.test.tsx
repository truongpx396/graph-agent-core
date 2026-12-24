// The Payment controls page, as a person uses it, against a fake API.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeApi, json } from "@/test/fakeApi";
import { PaymentControlsPage } from "./PaymentControlsPage";

afterEach(() => vi.unstubAllGlobals());

const hold = (overrides: object = {}) => ({
  hold_id: 1,
  invoice_id: "ERP-9",
  invoice_number: "INV-9",
  vendor: "umbrella",
  amount: "1240.00",
  currency: "EUR",
  reason: "bank_details_changed",
  proposed_by: "controller",
  since: "2026-12-10T10:00:00Z",
  age_days: 4,
  stage: "needs_call",
  next_step: "Phone the vendor on a number it had on file before the email, then record the call.",
  ...overrides,
});
const counts = (overrides: object = {}) => ({ outside: 0, redirected: 0, twice: 0, different: 0, unseen: 0, unplaced: 0, paid_twice: 0, ...overrides });
const check = (overrides: object = {}) => ({ first: "2026-12-01", last: "2026-12-15", how: "the month so far", money_out: 6, traced: 5, account_unchecked: 2, other_out: 0, counts: counts(), lines: [], ...overrides });
const overview = (overrides: object = {}) => ({ generated_at: "2026-12-15T09:00:00Z", holds: [], last_run: null, bank_check: null, ...overrides });

function show(body: object | (() => Response), props: { signedOut?: boolean } = {}, more: Parameters<typeof fakeApi>[0] = {}) {
  const respond = typeof body === "function" ? (body as () => Response) : () => json(body);
  const api = fakeApi({ "GET /v1/finance/overview": respond, ...more });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <PaymentControlsPage ready signedOut={props.signedOut ?? false} />
    </QueryClientProvider>,
  );
  return { api, user: userEvent.setup(), view };
}

describe("the Payment controls page", () => {
  it("lists each open hold with its amount exactly as sent, how long it has waited, the step it waits at and what to do next", async () => {
    const { view } = show(overview({ holds: [hold(), hold({ hold_id: 2, invoice_id: "ERP-115", invoice_number: "INV-115", vendor: "acme", amount: "900.50", currency: "USD", reason: "likely_duplicate", stage: "review", age_days: 0, next_step: "Check the invoice against its twin." })] }));

    await waitFor(() => expect(view.container.querySelectorAll(".hold-row")).toHaveLength(2));
    const [first, second] = [...view.container.querySelectorAll(".hold-row")].map((row) => row.textContent ?? "");
    expect(first).toContain("INV-9");
    expect(first).toContain("1240.00 EUR");
    expect(first).toContain("Needs a call");
    expect(first).toContain("held 4 days by controller");
    expect(first).toContain("Phone the vendor");
    expect(second).toContain("900.50 USD");
    expect(second).toContain("Likely duplicate: to review");
    expect(second).toContain("held today");
  });

  it("counts the holds that wait for a call and names the oldest, and says unknown, not zero, where there is no bank statement", async () => {
    const { view } = show(overview({ holds: [hold(), hold({ hold_id: 2, invoice_id: "ERP-8", age_days: 11 }), hold({ hold_id: 3, invoice_id: "ERP-7", stage: "ready_to_release", age_days: 2 })] }));

    await waitFor(() => expect(view.container.querySelectorAll(".control-tile")).toHaveLength(4));
    const tiles = [...view.container.querySelectorAll(".control-tile")].map((tile) => tile.textContent ?? "");
    expect(tiles[0]).toContain("Open holds3oldest 11 days");
    expect(tiles[1]).toContain("Waiting for a call2");
    expect(tiles[2]).toContain("Paid outside the controlunknownno bank statement loaded");
    expect(tiles[3]).toContain("none yet");
  });

  it("says what is missing instead of showing a zero that reads as all clear", async () => {
    const { view } = show(overview());

    expect(await screen.findByText(/No invoice is on hold/)).toBeTruthy();
    expect(screen.getByText("No payment run has been prepared yet.")).toBeTruthy();
    expect(screen.getByText(/No bank statement is loaded yet/)).toBeTruthy();
    expect(view.container.querySelector(".bank-line")).toBeNull();
  });

  it("shows the last run's payments per currency and each invoice it left out with the reason", async () => {
    const run = {
      id: "a90f1cc2acf4",
      prepared_by: "controller",
      prepared_at: "2026-12-14T09:30:00Z",
      execute_on: "2026-12-15",
      payments: 3,
      totals: { EUR: "2000.00", USD: "900.00" },
      left_out: [{ invoice_id: "ERP-115", invoice_number: "INV-115", vendor: "acme", amount: "900.00", currency: "USD", why: "on hold: likely duplicate" }],
    };
    const { view } = show(overview({ last_run: run }));

    await waitFor(() => expect(view.container.querySelector(".run-left-out")).not.toBeNull());
    expect(view.container.textContent).toContain("3 payments");
    expect(view.container.textContent).toContain("2000.00 EUR · 900.00 USD");
    expect(view.container.querySelector(".run-left-out")?.textContent).toContain("on hold: likely duplicate");
  });

  it("names a payment no run asked for, in words, with the bank's own name for who was paid, and says how many more there are", async () => {
    const lines = [{ kind: "outside", posted: "2026-12-12", who: "PAYSTREAM", amount: "1240.00", currency: "EUR", note: "no approved run asked for this payment" }];
    const { view } = show(overview({ bank_check: check({ counts: counts({ outside: 12 }), lines }) }));

    await waitFor(() => expect(view.container.querySelector(".bank-line")).not.toBeNull());
    expect(screen.getByText("Paid outside any run · 12")).toBeTruthy();
    expect(view.container.querySelector(".bank-line")?.textContent).toContain("PAYSTREAM");
    expect(view.container.querySelector(".bank-line")?.textContent).toContain("1240.00 EUR");
    expect(screen.getByText("and 11 more: ask the agent for the full list.")).toBeTruthy();
    expect(view.container.textContent).toContain("2 matched without the bank printing the account");
    expect(view.container.querySelectorAll(".control-tile")[2]?.textContent).toContain("12");
  });

  it("says every payment was asked for only when lines were looked at, and says there were none otherwise", async () => {
    const clean = show(overview({ bank_check: check() }));
    expect(await screen.findByText("Every payment out was asked for by an approved run.")).toBeTruthy();
    clean.view.unmount();

    show(overview({ bank_check: check({ money_out: 0, traced: 0 }) }));
    expect(await screen.findByText("No money-out lines in this period yet.")).toBeTruthy();
  });

  it("opens a hold's evidence record as text, which is shown as text and never run", async () => {
    const record = "Hold #1 on invoice INV-9 (ERP-9)\nVerdict: OPEN. <img src=x onerror=alert(1)>";
    const { api, user, view } = show(overview({ holds: [hold()] }), {}, { "GET /v1/finance/holds/ERP-9/evidence": () => new Response(record, { headers: { "Content-Type": "text/plain" } }) });

    await user.click(await screen.findByRole("button", { name: "Show the record" }));

    await waitFor(() => expect(view.container.querySelector(".hold-record-text")?.textContent).toBe(record));
    expect(view.container.querySelector(".hold-record-text img")).toBeNull();
    expect(api.sent("GET /v1/finance/holds/ERP-9/evidence")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Hide the record" }));
    expect(view.container.querySelector(".hold-record-text")).toBeNull();
  });

  it("tells someone who is not on the team so and offers no retry, and a failure that may pass offers one", async () => {
    const refused = show(() => json({ detail: "This route is for the team." }, 403));
    expect(await screen.findByText(/This page is for the team/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    refused.view.unmount();

    show(() => json({ detail: "down" }, 500));
    expect(await screen.findByText(/Couldn't load the payment controls/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("reads nothing for a signed-out person and says to sign in", async () => {
    const { api } = show(overview(), { signedOut: true });

    expect(await screen.findByText("Sign in to see the payment controls.")).toBeTruthy();
    expect(api.sent("GET /v1/finance/overview")).toHaveLength(0);
  });
});
