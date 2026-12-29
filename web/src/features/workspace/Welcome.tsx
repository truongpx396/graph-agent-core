import { useState } from "react";
import type { RuntimeAgent } from "@/shared/api";
import { cx } from "@/shared/lib/classes";
import { SUGGESTED_QUESTIONS } from "./domains";
import { Questions } from "./Questions";
import { useWorkspace } from "./store";

/** Enough to show what the agent is for; the rest are under "Try asking" beside the message box. */
const SHOWN = 4;

function About({ description }: { description: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="max-w-lg text-sm text-ink-2">
      <p className={cx(!open && "line-clamp-2")}>{description}</p>
      <button type="button" className="mt-1 cursor-pointer text-xs font-semibold text-accent" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Show less" : "Show more"}
      </button>
    </div>
  );
}

/** An empty conversation: what this agent is for, and a few things to try. Signed out there is nothing to offer: a question would only be refused. */
export function Welcome({ agent, signedOut, onAsk }: { agent: RuntimeAgent | undefined; signedOut: boolean; onAsk: (question: string) => void }) {
  const domain = useWorkspace((state) => state.domain);
  return (
    <div className="empty-conversation flex min-h-full flex-col items-center justify-center gap-3 py-6 text-center">
      {agent && <p className="text-xl font-semibold tracking-tight">{agent.display_name}</p>}
      {agent?.description ? <About key={domain} description={agent.description} /> : <p className="text-sm text-muted">{signedOut ? "Sign in to start a conversation." : "Ask a question to start."}</p>}
      {!signedOut && (
        <div className="mt-3 grid w-full grid-cols-2 gap-2 phone:grid-cols-1">
          <Questions questions={(SUGGESTED_QUESTIONS[domain] ?? []).slice(0, SHOWN)} onAsk={onAsk} />
        </div>
      )}
    </div>
  );
}
