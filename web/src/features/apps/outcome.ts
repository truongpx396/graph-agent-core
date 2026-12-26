import type { ConnectOutcome } from "./route";

/** What a connect that came back from the provider means, in words (contracts/http-api.md, the callback's kinds). */
export function outcomeText(outcome: ConnectOutcome, appName: string): { text: string; failed: boolean } | null {
  if (!outcome) return null;
  if ("connected" in outcome) return { text: `Connected. The agent can now use ${appName} through this account.`, failed: false };
  const words: Record<string, string> = {
    denied: `You didn't allow access in ${appName}, so nothing was connected.`,
    expired: "That sign-in took too long or was already used. Connect again.",
    browser_mismatch: "That sign-in was started in another browser, so nothing was connected. Start it again here.",
  };
  // Only the provider's own error is a failure (web/DESIGN.md: a refusal is not one), so only it is said in the danger tone.
  const text = words[outcome.error];
  return text ? { text, failed: false } : { text: `${appName} had a problem, so nothing was connected. Try again in a moment.`, failed: true };
}
