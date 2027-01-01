import {
  apiFetch,
  apiJson,
  errorFrom,
  type KnowledgeDecision,
  type KnowledgeDocumentChanges,
  type KnowledgeDocumentList,
  type KnowledgeDocumentText,
  type KnowledgeDraftChoice,
  type KnowledgeDraftList,
  type KnowledgeDraftsKept,
  type KnowledgeFact,
  type KnowledgeMap,
  type KnowledgePage,
  type KnowledgePageDetail,
  type KnowledgePageList,
  type KnowledgePageStart,
  type KnowledgeRelatedList,
  type KnowledgeReview,
  type KnowledgeSearch,
} from "@/shared/api";

const BASE = "/v1/knowledge";
const page = (id: string) => `${BASE}/pages/${encodeURIComponent(id)}` as const;

export const listPages = () => apiJson<KnowledgePageList>(`${BASE}/pages`);
export const getPage = (id: string) => apiJson<KnowledgePageDetail>(page(id));
export const listRelated = (id: string) => apiJson<KnowledgeRelatedList>(`${page(id)}/related`);
export const searchPages = (words: string) => apiJson<KnowledgeSearch>(`${BASE}/search?q=${encodeURIComponent(words)}`);
export const listReview = () => apiJson<KnowledgeReview>(`${BASE}/review`);
export const listDocuments = () => apiJson<KnowledgeDocumentList>(`${BASE}/documents`);
export const getDocument = (id: string) => apiJson<KnowledgeDocumentText>(`${BASE}/documents/${encodeURIComponent(id)}`);
export const getChanges = (id: string) => apiJson<KnowledgeDocumentChanges>(`${BASE}/documents/${encodeURIComponent(id)}/changes`);
export const getMap = () => apiJson<KnowledgeMap>(`${BASE}/map`);

export const startPage = (body: KnowledgePageStart) => apiJson<KnowledgePage>(`${BASE}/pages`, { method: "POST", json: body });
export const renamePage = ({ id, title }: { id: string; title: string }) => apiJson<KnowledgePage>(page(id), { method: "PATCH", json: { title } });
export const publishPage = ({ id, expected }: { id: string; expected: number | null }) => apiJson<KnowledgePage>(`${page(id)}/publish`, { method: "POST", json: { expected_version: expected } });
export const unpublishPage = (id: string) => apiJson<KnowledgePage>(`${page(id)}/unpublish`, { method: "POST" });
export const stateFact = ({ id, statement }: { id: string; statement: string }) => apiJson<KnowledgeFact>(`${page(id)}/facts`, { method: "POST", json: { statement } });
export const decideFact = ({ id, ...body }: { id: string } & KnowledgeDecision) => apiJson<KnowledgeFact>(`${BASE}/facts/${encodeURIComponent(id)}/decide`, { method: "POST", json: body });

export const findDrafts = (threadId: string) => apiJson<KnowledgeDraftList>(`${BASE}/drafts`, { method: "POST", json: { thread_id: threadId } });
export const keepDrafts = ({ threadId, drafts }: { threadId: string; drafts: KnowledgeDraftChoice[] }) =>
  apiJson<KnowledgeDraftsKept>(`${BASE}/drafts/keep`, { method: "POST", json: { thread_id: threadId, drafts } });

/** The zip, saved by the browser. Fetched and not linked to: a link carries no access token. */
export async function savePages(): Promise<void> {
  const response = await apiFetch(`${BASE}/export`);
  if (!response.ok) throw await errorFrom(response);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "knowledge-pages.zip";
  link.click();
  URL.revokeObjectURL(url);
}
