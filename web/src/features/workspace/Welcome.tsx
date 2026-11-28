import type { RuntimeAgent } from "@/shared/api";
import { chip } from "@/shared/lib/classes";
import { SUGGESTED_QUESTIONS } from "./domains";
import { useWorkspace } from "./store";

/** An empty conversation: what this agent is for, in one line, and one thing to try. */
export function Welcome({ agent, onAsk }: { agent: RuntimeAgent | undefined; onAsk: (question: string) => void }) {
  const domain = useWorkspace((state) => state.domain);
  const first = SUGGESTED_QUESTIONS[domain]?.[0];
  return (
    <div className="empty-conversation mt-8 flex flex-col items-center gap-2 text-center">
      {agent && <p className="text-sm font-semibold">{agent.display_name}</p>}
      <p className="max-w-md text-sm text-muted">{agent?.description.split(/(?<=\.)\s/)[0] || "Ask a question to start."}</p>
      {first && (
        <button type="button" className={chip} onClick={() => onAsk(first.text)}>
          {first.text}
        </button>
      )}
    </div>
  );
}
