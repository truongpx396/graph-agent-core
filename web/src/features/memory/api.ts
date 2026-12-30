import { apiFetch, apiJson, errorFrom, type MemorySuggestionList } from "@/shared/api";

const url = (threadId: string): `/${string}` => `/chat/sessions/${encodeURIComponent(threadId)}/memory-suggestions`;

export const listSuggestions = (threadId: string) => apiJson<MemorySuggestionList>(url(threadId));
/** Reads what the person wrote since the last time. The server decides whether a look is due, and answers with what is open either way. */
export const lookForSuggestions = (threadId: string) => apiJson<MemorySuggestionList>(url(threadId), { method: "POST" });
export async function answerSuggestion(threadId: string, id: string, remember: boolean): Promise<void> {
  const response = await apiFetch(`${url(threadId)}/${encodeURIComponent(id)}`, { method: "POST", json: { remember } });
  if (!response.ok) throw await errorFrom(response);
}
