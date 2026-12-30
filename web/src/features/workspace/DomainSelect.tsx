import { type ReactNode, useEffect } from "react";
import type { RuntimeAgent } from "@/shared/api";
import { control, cx, label, retryLine } from "@/shared/lib/classes";
import { workspaceDot } from "./dots";
import { useWorkspace } from "./store";

/** `about`: what stands beside the name, composed by the app. */
export function DomainSelect({ agents, failed, onRetry, about }: { agents: RuntimeAgent[]; failed: boolean; onRetry: () => void; about?: ReactNode }) {
  const domain = useWorkspace((state) => state.domain);
  const setDomain = useWorkspace((state) => state.setDomain);
  const index = agents.findIndex((agent) => agent.id === domain);
  // A deployment shows only the domains it enables (ENABLED_DOMAINS): when the one the page started on is not among them, start on the first one that is.
  useEffect(() => {
    const first = agents[0];
    if (first && index < 0) setDomain(first.id);
  }, [agents, index, setDomain]);
  // The current one is always an option, also before the card has arrived.
  const options = index >= 0 ? agents : [{ id: domain, display_name: domain }, ...agents];
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor="domainSelect" className={label}>
        Agent
      </label>
      <div className="flex items-center gap-2">
        <span aria-hidden="true" className={cx("domain-dot size-2.5 shrink-0 rounded-full", workspaceDot(index))} />
        <select
          id="domainSelect"
          className={cx(control, "min-w-0 flex-1")}
          title="Which agent this conversation is with. It needs a worker that serves the domain."
          value={domain}
          onChange={(event) => setDomain(event.target.value)}
        >
          {options.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.display_name}
            </option>
          ))}
        </select>
        {about}
      </div>
      {failed && agents.length === 0 && (
        <p className={retryLine}>
          Couldn't load the domains ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={onRetry}>
            Retry
          </button>
        </p>
      )}
    </div>
  );
}
