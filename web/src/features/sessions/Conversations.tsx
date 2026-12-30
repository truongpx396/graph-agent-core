// The conversation column: a new one, a search over the titles, then the person's own and the team's. What a pipeline started is on a page of its own
// (SystemRuns.tsx). The ids `newChat` and
// `conversationSearch` are what the tests find things by.
import { useState } from "react";
import { useChat } from "@/features/chat";
import { control, cx } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { useSessions } from "./queries";
import { matches } from "./search";
import { SessionList } from "./SessionList";

export interface ListProps {
  ready: boolean;
  signedOut: boolean;
  names: Record<string, string>;
  /** What to look for in the titles; empty shows every conversation. */
  query: string;
  /** A conversation was chosen, or a new one started: the chat is shown. */
  onOpen: () => void;
}

export function Conversations({ ready, signedOut, names, onOpen }: Omit<ListProps, "query">) {
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const startFresh = useChat((state) => state.startFresh);
  const { data: everything = [] } = useSessions(ready && !signedOut);
  const sessions = everything.filter((session) => !session.system_run);
  const [typed, setTyped] = useState("");
  const query = typed.trim();
  const nothing = query !== "" && !sessions.some((session) => matches(session, query));
  const lists = { ready, signedOut, names, query, onOpen };
  return (
    <>
      <div className="flex shrink-0 flex-col gap-2 px-3 pb-2">
        <button
          type="button"
          id="newChat"
          className="flex cursor-pointer items-center justify-center gap-2 rounded-lg bg-accent px-3 py-2 text-sm font-semibold text-accent-contrast enabled:hover:bg-accent-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-default disabled:opacity-50 phone:min-h-11"
          disabled={streaming}
          onClick={() => {
            startFresh();
            onOpen();
          }}
        >
          <Icon name="plus" label="" className="size-4" />
          New conversation
        </button>
        {!signedOut && sessions.length > 0 && (
          <input
            id="conversationSearch"
            type="search"
            className={cx(control, "w-full")}
            placeholder="Search conversations"
            aria-label="Search conversations"
            title="Searches the titles, in every domain"
            autoComplete="off"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        )}
        {nothing && <p className="search-empty px-1 py-2 text-xs text-muted">No conversation has “{query}” in its title.</p>}
      </div>
      <SessionList {...lists} />
    </>
  );
}
