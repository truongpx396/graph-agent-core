import type { AppDetail } from "@/shared/api";
import type { Disconnected } from "./queries";
import type { ConnectOutcome } from "./route";

/** What a connect that came back from the provider means, in words (contracts/http-api.md, the callback's kinds). */
export function outcomeText(outcome: ConnectOutcome, appName: string): { text: string; failed: boolean } | null {
  if (!outcome || "choose" in outcome) return null;
  if ("connected" in outcome) return { text: `Connected. The agent can now use ${appName} through this account.`, failed: false };
  const words: Record<string, string> = {
    denied: `You didn't allow access in ${appName}, so nothing was connected.`,
    expired: "That sign-in took too long or was already used. Connect again.",
    browser_mismatch: "That sign-in was started in another browser, so nothing was connected. Start it again here.",
    other_account: "You signed in with a different account or workspace, so nothing was changed. Reconnect again and pick the one listed here.",
    nothing_shared: `${appName} shared nothing that can be connected here. Connect again and select what the agent may use: a Page you manage, for Facebook.`,
  };
  // Only the provider's own error is a failure (web/DESIGN.md: a refusal is not one), so only it is said in the danger tone.
  const text = words[outcome.error];
  return text ? { text, failed: false } : { text: `${appName} had a problem, so nothing was connected. Try again in a moment.`, failed: true };
}

/** What disconnecting did. The account is always gone from here; what differs is whether the provider still lists the access. */
export function disconnectedText(name: string, app: Pick<AppDetail, "name" | "method" | "secret_label" | "secret_help">, done: Disconnected): string {
  const appName = app.name;
  const gone = `${name} is disconnected, and the agent can no longer use it.`;
  if (done.still_used) return `${gone} The provider still lists the access, because another account connected here uses the same sign-in. It is withdrawn when the last one is disconnected.`;
  if (done.revoked_at_provider === true) return gone;
  if (done.revoked_at_provider === false) return `${gone} ${appName} did not confirm that access was withdrawn, so it may still list it: remove it in that account's own settings.`;
  if (app.method === "secret") {
    return `${gone} The ${(app.secret_label ?? "secret").toLowerCase()} itself still works for whoever has it, until it is replaced where it was made. ${app.secret_help ?? ""}`.trim();
  }
  return `${gone} ${appName} has no way to withdraw access from here: remove it in ${appName}'s own settings.`;
}
