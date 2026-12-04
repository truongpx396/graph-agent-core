import { type FormEvent, useState } from "react";
import type { Connector } from "@/shared/api";
import { button, control, cx, label } from "@/shared/lib/classes";
import { useConnectorActions } from "./queries";

export interface AgentOption {
  id: string;
  name: string;
}

/**
 * Adds a Slack connector, or changes one. A saved URL is never sent back by the API (it is a credential), so editing shows an empty URL
 * field that means "keep the stored one"; typing in it replaces it.
 */
export function ConnectorForm({ agents, existing, onDone }: { agents: AgentOption[]; existing?: Connector; onDone: () => void }) {
  const { create, update } = useConnectorActions();
  const [name, setName] = useState(existing?.name ?? "");
  const [url, setUrl] = useState("");
  const [domains, setDomains] = useState<string[]>(existing?.domains ?? []);
  const [enabled, setEnabled] = useState(existing?.enabled ?? true);
  const save = existing ? update : create;

  const toggle = (id: string) => setDomains((now) => (now.includes(id) ? now.filter((other) => other !== id) : [...now, id]));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const done = { onSuccess: onDone };
    if (existing) update.mutate({ id: existing.id, name: name.trim(), webhook_url: url.trim() || null, domains, enabled }, done);
    else create.mutate({ kind: "slack", name: name.trim(), webhook_url: url.trim(), domains, enabled }, done);
  };

  return (
    <form id="connectorForm" className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-4" onSubmit={submit}>
      <h3 className="text-sm font-semibold">{existing ? `Edit ${existing.name}` : "Add a Slack channel"}</h3>
      <label className="flex flex-col gap-1 text-sm">
        <span className={label}>Name</span>
        <input id="connectorName" className={control} placeholder="#ops-alerts" maxLength={60} required value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        <span className={label}>Incoming webhook URL</span>
        {/* A password field: the URL is a credential, so it is not shown over a shoulder and a browser does not offer to remember it. */}
        <input
          id="connectorUrl"
          type="password"
          autoComplete="off"
          className={control}
          placeholder={existing ? `Keep the saved one (ends …${existing.webhook_hint})` : "https://hooks.slack.com/services/…"}
          required={!existing}
          value={url}
          onChange={(event) => setUrl(event.target.value)}
        />
        <span className="text-xs text-muted">Create one in your Slack app under Incoming Webhooks. Only hooks.slack.com addresses are accepted. It is stored here and never shown again.</span>
      </label>
      <fieldset className="flex flex-col gap-1.5 text-sm">
        <legend className={cx(label, "mb-1")}>Notices from</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {agents.map((agent) => (
            <label key={agent.id} className="flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" className="accent-accent" checked={domains.includes(agent.id)} onChange={() => toggle(agent.id)} />
              {agent.name}
            </label>
          ))}
        </div>
        <span className="text-xs text-muted">{domains.length === 0 ? "None ticked: every agent's notices are sent." : "Only the ticked agents' notices are sent."}</span>
      </fieldset>
      <label className="flex cursor-pointer items-center gap-1.5 text-sm">
        <input type="checkbox" className="accent-accent" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
        Send notices to this channel
      </label>
      {save.isError && (
        <p role="alert" className="connector-error text-xs text-danger">
          {save.error.message}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" id="connectorSave" className="cursor-pointer rounded-lg bg-accent px-3.5 py-1.5 text-sm font-semibold text-accent-contrast enabled:hover:bg-accent-hover disabled:cursor-default disabled:opacity-50" disabled={save.isPending}>
          {existing ? "Save changes" : "Add channel"}
        </button>
        <button type="button" className={button} onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}
