// What the team looks at to know the payment control is working: the open holds and where each waits, the last payment run and what it left out, and the bank's money-out lines
// of the month so far traced back to the runs. The server counted every figure (`GET /v1/finance/overview`); this says them, and where nothing is behind a part it says so rather
// than showing a zero. The id `paymentControls` and the classes `control-tile`, `hold-row`, `hold-stage`, `run-left-out` and `bank-line` are what the tests find it by.
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, type BankCheck, type BankCheckLine, type LastRun, type OpenHold } from "@/shared/api";
import { button, cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { downloadEvidenceCsv, evidenceText } from "./api";
import { useOverview } from "./queries";
import { age, KIND, KINDS, money, STAGE } from "./wording";

const tone = {
  attention: "bg-accent text-accent-contrast",
  ready: "bg-accent-soft text-accent",
  waiting: "bg-surface-hover text-ink-2",
} as const;
const box = "rounded-xl border border-line bg-surface p-3";
const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function Tile({ name, value, note, alert = false }: { name: string; value: string; note: string; alert?: boolean }) {
  return (
    <div className={cx(box, "control-tile flex flex-col gap-0.5")}>
      <span className={label}>{name}</span>
      <span className={cx("text-xl font-semibold", alert && "text-danger")}>{value}</span>
      <span className="text-xs text-muted">{note}</span>
    </div>
  );
}

/** A hold's evidence record, opened on demand as the lines the agent shows, or saved as a CSV. */
function Record({ invoiceId }: { invoiceId: string }) {
  const [open, setOpen] = useState(false);
  const read = useMutation({ mutationFn: () => evidenceText(invoiceId) });
  const save = useMutation({ mutationFn: () => downloadEvidenceCsv(invoiceId) });
  const toggle = () => {
    if (!open && read.data === undefined) read.mutate();
    setOpen(!open);
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={cx(button, "hold-record")} aria-expanded={open} onClick={toggle}>
          {open ? "Hide the record" : "Show the record"}
        </button>
        <button type="button" className={button} disabled={save.isPending} onClick={() => save.mutate()}>
          Download CSV
        </button>
        {save.isError && <span className="text-xs text-danger">Couldn't save the CSV: {save.error.message}</span>}
      </div>
      {open && read.isPending && <div className={cx(skeleton, "h-16")} aria-hidden />}
      {open && read.isError && <p className={retryLine}>Couldn't load the record: {read.error.message}</p>}
      {open && read.data !== undefined && <pre className="hold-record-text relative max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-elevated p-2.5 font-mono text-xs text-ink-2">{read.data}</pre>}
    </>
  );
}

function Hold({ hold }: { hold: OpenHold }) {
  const stage = STAGE[hold.stage] ?? { words: hold.stage, tone: "waiting" as const };
  return (
    <li className={cx(box, "hold-row flex flex-col gap-2")}>
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="font-semibold">{hold.invoice_number || hold.invoice_id}</span>
        <span className="text-sm text-ink-2">{hold.vendor || "vendor unknown"}</span>
        <span className="ml-auto font-mono text-sm">{money(hold.amount, hold.currency)}</span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span className={cx("hold-stage rounded-full px-2 py-0.5 font-semibold", tone[stage.tone])}>{stage.words}</span>
        <span>
          {hold.reason === "bank_details_changed" ? "Bank details changed" : "Likely duplicate"} · held {age(hold.age_days)} by {hold.proposed_by}
        </span>
      </div>
      <p className="text-sm text-ink-2">{hold.next_step}</p>
      <Record invoiceId={hold.invoice_id} />
    </li>
  );
}

function Run({ run }: { run: LastRun }) {
  const totals = Object.entries(run.totals).map(([currency, amount]) => money(amount, currency));
  return (
    <div className={cx(box, "flex flex-col gap-2")}>
      <p className="text-sm">
        <span className="font-semibold">{run.payments === 1 ? "1 payment" : `${run.payments} payments`}</span>
        {totals.length > 0 && <span className="font-mono"> · {totals.join(" · ")}</span>}
      </p>
      <p className="text-xs text-muted">
        Prepared by {run.prepared_by}, {when(run.prepared_at)} · the bank executes it on {run.execute_on}
      </p>
      {run.left_out.length === 0 ? (
        <p className="text-xs text-muted">Nothing was left out.</p>
      ) : (
        <>
          <h4 className={label}>Left out · {run.left_out.length}</h4>
          <ul className="flex flex-col gap-1.5">
            {run.left_out.map((item) => (
              <li key={`${item.invoice_id}-${item.why}`} className="run-left-out text-sm">
                <span className="font-medium">{item.invoice_number || item.invoice_id}</span> · {item.vendor} · <span className="font-mono text-xs">{money(item.amount, item.currency)}</span>
                <span className="block text-xs text-ink-2">{item.why}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function Line({ line }: { line: BankCheckLine }) {
  return (
    <li className="bank-line text-sm">
      <span className="text-muted">{line.posted ?? "no date"}</span> · {line.who} · <span className="font-mono text-xs">{money(line.amount, line.currency)}</span>
      <span className="block text-xs text-ink-2">{line.note}</span>
    </li>
  );
}

const seriousCount = (check: BankCheck) => KINDS.filter((kind) => KIND[kind].serious).reduce((sum, kind) => sum + (check.counts[kind] ?? 0), 0);

function Check({ check }: { check: BankCheck }) {
  const flagged = KINDS.filter((kind) => (check.counts[kind] ?? 0) > 0);
  return (
    <div className={cx(box, "flex flex-col gap-3")}>
      <p className="text-xs text-muted">
        {check.first} to {check.last} · {check.money_out} money-out lines looked at · {check.traced} matched an approved run · {check.other_out} to someone who is not a vendor
        {check.account_unchecked > 0 && ` · ${check.account_unchecked} matched without the bank printing the account`}
      </p>
      {flagged.length === 0 && (
        <p className="text-sm">{check.money_out === 0 ? "No money-out lines in this period yet." : "Every payment out was asked for by an approved run."}</p>
      )}
      {flagged.map((kind) => {
        const rows = check.lines.filter((line) => line.kind === kind);
        const more = (check.counts[kind] ?? 0) - rows.length;
        return (
          <div key={kind} className="flex flex-col gap-1.5">
            <h4 className={cx(label, KIND[kind].serious && "text-danger")}>
              {KIND[kind].words} · {check.counts[kind]}
            </h4>
            <ul className="flex flex-col gap-1.5">
              {rows.map((line) => (
                <Line key={`${line.kind}-${line.posted}-${line.who}-${line.amount}-${line.note}`} line={line} />
              ))}
            </ul>
            {more > 0 && <p className="text-xs text-muted">and {more} more: ask the agent for the full list.</p>}
          </div>
        );
      })}
    </div>
  );
}

export function PaymentControlsPage({ ready, signedOut }: { ready: boolean; signedOut: boolean }) {
  const { data, isPending, isError, error, refetch } = useOverview(ready && !signedOut);
  const forbidden = error instanceof ApiError && error.status === 403;
  const needCall = data?.holds.filter((hold) => hold.stage === "needs_call").length ?? 0;
  const oldest = data?.holds.reduce<number | null>((most, hold) => (hold.age_days === null || hold.age_days === undefined ? most : Math.max(most ?? 0, hold.age_days)), null) ?? null;
  const check = data?.bank_check ?? null;
  const outside = check ? seriousCount(check) : null;
  return (
    <section id="paymentControls" aria-labelledby="paymentControlsTitle" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
      <h2 id="paymentControlsTitle" className="text-base font-semibold" title="What the control recorded and what its rules counted: the agent writes none of these figures.">
        Payment controls
      </h2>
      {signedOut && <p className={retryLine}>Sign in to see the payment controls.</p>}
      {!signedOut && isPending && ready && <div className={cx(skeleton, "h-40")} aria-hidden />}
      {!signedOut && forbidden && <p className={retryLine}>This page is for the team: ask someone who works the payment control to open it.</p>}
      {!signedOut && isError && !forbidden && (
        <p className={retryLine}>
          Couldn't load the payment controls ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
            Retry
          </button>
        </p>
      )}
      {data && (
        <>
          <div className="grid grid-cols-2 gap-2 min-[560px]:grid-cols-4">
            <Tile name="Open holds" value={String(data.holds.length)} note={oldest === null ? "none waiting" : `oldest ${age(oldest)}`} />
            <Tile name="Waiting for a call" value={String(needCall)} note="bank-details holds with no call" />
            <Tile
              name="Paid outside the control"
              value={outside === null ? "unknown" : String(outside)}
              note={outside === null ? "no bank statement loaded" : "outside a run, elsewhere, twice or a different amount"}
              alert={(outside ?? 0) > 0}
            />
            <Tile name="Left out of the last run" value={data.last_run ? String(data.last_run.left_out.length) : "none yet"} note={data.last_run ? `of ${data.last_run.payments + data.last_run.left_out.length} bills asked for` : "no run prepared"} />
          </div>
          <h3 className={label}>Open holds</h3>
          {data.holds.length === 0 ? (
            <p className="holds-empty text-sm text-muted">No invoice is on hold. A hold appears here when the agent proposes one and a person approves it.</p>
          ) : (
            <ul className="flex flex-col gap-2">
              {data.holds.map((hold) => (
                <Hold key={hold.hold_id} hold={hold} />
              ))}
            </ul>
          )}
          <h3 className={label}>Last payment run</h3>
          {data.last_run ? <Run run={data.last_run} /> : <p className="text-sm text-muted">No payment run has been prepared yet.</p>}
          <h3 className={label}>Bank check · month so far</h3>
          {check ? <Check check={check} /> : <p className="text-sm text-muted">No bank statement is loaded yet, so there is nothing to check against the runs.</p>}
        </>
      )}
    </section>
  );
}
