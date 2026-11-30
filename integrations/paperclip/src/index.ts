// The entry Paperclip loads: https://docs.paperclip.ing, "external adapters". README.md says how to set it up.
import type { ServerAdapterModule } from "@paperclipai/adapter-utils";

import { CONFIG_ENV } from "./config.js";
import { testEnvironment } from "./environment.js";
import { execute } from "./execute.js";

const DOC = `# graph_agent_core

Runs a graph-agent-core agent for the task's responsible user. A write waits for that user: a card appears on the task, and only their
own answer is passed on.

The server, the platform's key and each company's tenant are set by the Paperclip host's operator, in the file ${CONFIG_ENV} names.

Settings of an agent:
- domain: which agent of the runtime answers. Needed when the company may use more than one.
- approvals: "ask" (default) shows a card for each pause; "unattended" declines everything that needs approval.
- statusWhenAnswered: "done" (default) closes the task with the answer; "leave" does not change it.
- timeoutSec: how long a run may take before the turn is stopped (default 600).
`;

export function createServerAdapter(): ServerAdapterModule {
  return {
    type: "graph_agent_core",
    execute: (ctx) => execute(ctx, { env: process.env }),
    testEnvironment: (ctx) => testEnvironment(ctx, process.env),
    // The run's token says whom the run is for, and is how the cards are made.
    supportsLocalAgentJwt: true,
    models: [],
    agentConfigurationDoc: DOC,
    getConfigSchema: () => ({
      fields: [
        { key: "domain", label: "Domain", type: "text", hint: "Which agent of the runtime answers, such as support" },
        {
          key: "approvals",
          label: "Approvals",
          type: "select",
          default: "ask",
          options: [
            { label: "Ask the responsible user", value: "ask" },
            { label: "Unattended: decline every write", value: "unattended" },
          ],
        },
        {
          key: "statusWhenAnswered",
          label: "Task status after an answer",
          type: "select",
          default: "done",
          options: [
            { label: "Mark done", value: "done" },
            { label: "Leave as it is", value: "leave" },
          ],
        },
        { key: "timeoutSec", label: "Time limit (seconds)", type: "number", default: 600 },
      ],
    }),
  };
}
