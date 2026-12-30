import { apiJson, type UnansweredList, type UnansweredSettle, type UnansweredSettled } from "@/shared/api";

export const listUnanswered = () => apiJson<UnansweredList>("/v1/unanswered-questions");
export const settleUnanswered = (body: UnansweredSettle) => apiJson<UnansweredSettled>("/v1/unanswered-questions/settle", { method: "POST", json: body });
