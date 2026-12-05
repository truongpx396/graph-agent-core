import { useState } from "react";
import type { Connector } from "@/shared/api";
import { button, cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { type AgentOption, ConnectorForm } from "./ConnectorForm";
import { useConnectorActions, useConnectors } from "./queries";

/** Which agents a connector carries, in the page's words. */
const scope = (connector: Connector, agents: AgentOption[]) =>
  connector.domains.length === 0 ? "Every agent" : connector.domains.map((id) => agents.find((agent) => agent.id === id)?.name ?? id).join(", ");

function Row({ connector, agents, canEdit, onEdit }: { connector: Connector; agents: AgentOption[]; canEdit: boolean; onEdit: () => void }) {
  const { remove, test, update } = useConnectorActions();
  const [confirming, setConfirming] = useState(false);
  const result = test.data;
  return (
    <li className="connector-row flex flex-col gap-2 rounded-xl border border-line bg-surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{connector.name}</span>
        <span className={cx("rounded-full px-2 text-[0.7rem] font-semibold", connector.enabled ? "bg-accent-soft text-accent" : "bg-surface-hover text-muted")}>{connector.enabled ? "On" : "Off"}</span>
        <span className="ml-auto text-xs text-muted">Slack · …{connector.webhook_hint}</span>
      </div>
      <p className="text-xs text-ink-2">Notices from: {scope(connector, agents)}</p>
      {canEdit && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={cx(button, "connector-test")} disabled={test.isPending} onClick={() => test.mutate(connector.id)}>
            {test.isPending ? "Sending…" : "Send a test"}
          </button>
          <button type="button" className={button} disabled={update.isPending} onClick={() => update.mutate({ id: connector.id, name: connector.name, webhook_url: null, domains: connector.domains, enabled: !connector.enabled })}>
            {connector.enabled ? "Turn off" : "Turn on"}
          </button>
          <button type="button" className={button} onClick={onEdit}>
            Edit
          </button>
          {confirming ? (
            <>
              <button type="button" className={cx(button, "connector-confirm-delete text-danger")} disabled={remove.isPending} onClick={() => remove.mutate(connector.id)}>
                Remove for good
              </button>
              <button type="button" className={button} onClick={() => setConfirming(false)}>
                Keep it
              </button>
            </>
          ) : (
            <button type="button" className={cx(button, "text-danger")} onClick={() => setConfirming(true)}>
              Remove
            </button>
          )}
        </div>
      )}
      {/* One line for the last thing that happened, said where the person is looking. */}
      <output className="connector-result block min-h-4 text-xs">
        {result && (result.delivered ? <span className="text-success">Delivered: check the channel.</span> : <span className="text-danger">Not delivered: {result.detail}</span>)}
        {test.isError && <span className="text-danger">Could not send the test: {test.error.message}</span>}
        {update.isError && <span className="text-danger">{update.error.message}</span>}
        {remove.isError && <span className="text-danger">{remove.error.message}</span>}
      </output>
    </li>
  );
}

/**
 * Where the tenant's critical notices go. The support, sales and ops agents already tell a team channel about an escalation, a hand-off or an incident; each
 * connector here is a Slack channel that also gets that text. It carries notices out only: answering an approval is the chat's, or the Slack approvals bot's (specs/030), which is a client of the chat API and not a connector.
 */
export function ConnectorsPage({ ready, signedOut, agents }: { ready: boolean; signedOut: boolean; agents: AgentOption[] }) {
  const { data, isPending, isError, refetch } = useConnectors(ready && !signedOut);
  // `adding` is the form for a new channel; `editing` is the id of the one being changed. Never both.
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const canEdit = data?.can_edit ?? false;
  return (
    <section id="connectorsPage" aria-labelledby="connectorsTitle" className="relative flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pb-6">
      <div className="flex flex-col gap-1">
        <h2 id="connectorsTitle" className="text-base font-semibold">
          Connectors
        </h2>
        <p className="text-sm text-ink-2">
          Send your agents' critical notices (a support escalation, a sales hand-off, an ops incident) to a Slack channel as they happen. Each connector can carry every agent or only the ones you pick.
        </p>
        <p className="text-xs text-muted">
          A channel here only carries notices: it cannot answer an approval. A pause that needs you waits in the chat, under "Needs you", and, where your administrator has set up the Slack approvals bot and you
          have connected your Slack user with /agent login, in your Slack direct messages with Approve and Reject buttons.
        </p>
      </div>
      {signedOut && <p className={retryLine}>Sign in to see and change this organization's connectors.</p>}
      {!signedOut && isPending && ready && <div className={cx(skeleton, "h-20")} aria-hidden />}
      {!signedOut && isError && (
        <p className={retryLine}>
          Couldn't load the connectors ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
            Retry
          </button>
        </p>
      )}
      {data && (
        <>
          <div className="flex items-center gap-2">
            <h3 className={label}>Channels</h3>
            {canEdit && !adding && editing === null && (
              <button type="button" id="connectorAdd" className={cx(button, "ml-auto")} onClick={() => setAdding(true)}>
                Add a Slack channel
              </button>
            )}
          </div>
          {!canEdit && <p className="text-xs text-muted">You can see these but not change them: this deployment limits that to named people.</p>}
          {adding && <ConnectorForm agents={agents} onDone={() => setAdding(false)} />}
          {data.connectors.length === 0 && !adding && <p className="connectors-empty text-sm text-muted">No channel yet. Until you add one, notices reach only this deployment's own team channel.</p>}
          <ul className="flex flex-col gap-2">
            {data.connectors.map((connector) =>
              editing === connector.id ? (
                <li key={connector.id}>
                  <ConnectorForm agents={agents} existing={connector} onDone={() => setEditing(null)} />
                </li>
              ) : (
                <Row key={connector.id} connector={connector} agents={agents} canEdit={canEdit} onEdit={() => setEditing(connector.id)} />
              ),
            )}
          </ul>
        </>
      )}
    </section>
  );
}
