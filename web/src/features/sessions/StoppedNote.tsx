// A team run whose last turn stopped before it finished (RUNTIME_PATTERNS.md 163): nobody watched its stream, so without this the conversation looked like one
// the agent had nothing to say in. Shown above the composer with what can be done about it, and only until something happens in it here (a live turn has its own
// ending). The id `runStopped` is what the tests find it by.
import { useChat } from "@/features/chat";
import { useSessions } from "./queries";
import { STOPPED } from "./SystemRuns";

export function StoppedNote({ enabled }: { enabled: boolean }) {
  const threadId = useChat((state) => state.threadId);
  const quiet = useChat((state) => state.turn === null && state.entries.length === 0);
  const canSend = useChat((state) => state.access?.canSend !== false);
  const { data: sessions = [] } = useSessions(enabled);
  const run = sessions.find((session) => session.thread_id === threadId && session.system_run);
  if (!run?.stopped || !quiet) return null;
  return (
    <output id="runStopped" className="mb-2 block rounded-lg border border-danger bg-danger-soft px-3 py-2 text-sm text-ink-2">
      <span className="font-semibold text-danger">Stopped: {STOPPED[run.stopped]}.</span> The last turn ended before it finished, and nothing more happens on its own:{" "}
      {canSend ? "send a message to continue it." : "an approver can send a message to continue it."}
    </output>
  );
}
