import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useWorkspace } from "@/features/workspace";
import { useSettled } from "@/shared/lib/useSettled";
import { decideFact, findDrafts, getChanges, getDocument, getMap, getPage, keepDrafts, listDocuments, listPages, listRelated, listReview, publishPage, renamePage, savePages, searchPages, startPage, stateFact, unpublishPage } from "./api";

const KEY = "knowledge";
/** While a document waits to be read or is being read, the list of them is asked for again. */
const READING_MS = 10_000;

/** What a person sees depends on who they are, so the cache key names who is asking. */
function useScope() {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  return [KEY, tenant, principal] as const;
}

export function usePages(enabled: boolean) {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "pages"], queryFn: listPages, enabled });
}

/** Whether this person has knowledge pages here, and may change them. Asked once for the navigation, so a deployment that does not use them shows nothing. */
export function useKnowledge(enabled: boolean) {
  const { data } = usePages(enabled);
  const edits = data !== undefined && data.can_edit && data.reads_documents;
  return { shown: edits || (data?.pages?.length ?? 0) > 0, edits, waiting: edits ? (data.pages ?? []).reduce((sum, page) => sum + (page.waiting ?? 0) + (page.gone ?? 0), 0) : 0 };
}

export function usePage(id: string) {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "page", id], queryFn: () => getPage(id) });
}

export function useRelated(id: string) {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "related", id], queryFn: () => listRelated(id) });
}

/** One letter is in every line. */
const SEARCH_MIN = 2;
const SEARCH_MAX = 100;
const TYPING_MS = 250;

/** The lines of pages that have these words, asked for once the typing stops. What was found stays until the next answer, so the list does not blink at each letter. */
export function useSearch(typed: string) {
  const scope = useScope();
  const words = typed.trim().slice(0, SEARCH_MAX);
  const asked = useSettled(words, TYPING_MS);
  const enabled = words.length >= SEARCH_MIN;
  const query = useQuery({ queryKey: [...scope, "search", asked], queryFn: () => searchPages(asked), enabled: enabled && asked.length >= SEARCH_MIN, placeholderData: keepPreviousData });
  return { enabled, query, settled: asked === words && !query.isPlaceholderData };
}

export function useReview() {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "review"], queryFn: listReview });
}

export function useDocuments() {
  const scope = useScope();
  return useQuery({
    queryKey: [...scope, "documents"],
    queryFn: listDocuments,
    refetchInterval: ({ state }) => (state.data?.documents?.some((doc) => doc.status === "waiting" || doc.status === "reading") ? READING_MS : false),
  });
}

export function useDocument(id: string) {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "document", id], queryFn: () => getDocument(id) });
}

export function useChanges(id: string) {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "changes", id], queryFn: () => getChanges(id) });
}

export function useMap() {
  const scope = useScope();
  return useQuery({ queryKey: [...scope, "map"], queryFn: getMap });
}

/** A change to one fact can show on every one of these pages (its page, the review, the map), so all of them are read again. A refused one too: somebody else was first. */
function useChange<Input, Output>(change: (input: Input) => Promise<Output>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: change, onSettled: () => client.invalidateQueries({ queryKey: [KEY] }) });
}

export const useDecide = () => useChange(decideFact);
export const useStart = () => useChange(startPage);
export const useRename = () => useChange(renamePage);
export const usePublish = () => useChange(publishPage);
export const useUnpublish = () => useChange(unpublishPage);
export const useStateFact = () => useChange(stateFact);
export const useKeepDrafts = () => useChange(keepDrafts);
/** Reading a conversation spends a model call, so it is a press of a button and never something a page does by itself when it opens. */
export const useFindDrafts = () => useMutation({ mutationFn: findDrafts });
export const useSavePages = () => useMutation({ mutationFn: savePages });
