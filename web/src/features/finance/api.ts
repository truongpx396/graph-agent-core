import { apiFetch, apiJson, errorFrom, type FinanceOverview } from "@/shared/api";

export const getOverview = () => apiJson<FinanceOverview>("/v1/finance/overview");

const record = (invoiceId: string, format: "text" | "csv") => `/v1/finance/holds/${encodeURIComponent(invoiceId)}/evidence?format=${format}` as const;

/**
 * A hold's evidence record as plain lines. Read through the API client and shown as text: a link would not carry the person's credential, and the HTML form is a page of other
 * people's words that the server keeps from running anything by headers a blob would lose.
 */
export async function evidenceText(invoiceId: string): Promise<string> {
  const response = await apiFetch(record(invoiceId, "text"));
  if (!response.ok) throw await errorFrom(response);
  return response.text();
}

/** The same record as a CSV file the person saves (one row per event). */
export async function downloadEvidenceCsv(invoiceId: string): Promise<void> {
  const response = await apiFetch(record(invoiceId, "csv"));
  if (!response.ok) throw await errorFrom(response);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `hold-evidence-${invoiceId.replace(/[^A-Za-z0-9._-]/g, "_")}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}
