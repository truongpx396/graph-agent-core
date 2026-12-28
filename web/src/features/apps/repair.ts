import type { AppAccount, AppDetail, ConnectPrompt } from "@/shared/api";

/** What the conversation's card can offer: sign in again to the account that broke, connect one, or nothing this person may do. */
export type Offer = { kind: "reconnect"; account: AppAccount } | { kind: "connect"; scope: "personal" | "team"; words: string; teamBroke: boolean } | { kind: "ask" };

/** The agent uses the person's own account in use, else the team's (research.md R4): the one that must be connected again is found the same way. */
export function brokenAccount(app: AppDetail): { account: AppAccount; team: boolean } | null {
  const mine = app.accounts.yours.find((account) => account.in_use);
  const account = mine ?? app.accounts.team.find((candidate) => candidate.in_use);
  return account?.status === "needs_reconnect" ? { account, team: !mine } : null;
}

export function offerFor(prompt: ConnectPrompt, app: AppDetail | undefined): Offer {
  // The app's page has not loaded: the server still decides.
  if (!app) return { kind: "connect", scope: "personal", words: prompt.kind === "needs_reconnect" ? "Reconnect" : "Connect", teamBroke: false };
  const broken = prompt.kind === "needs_reconnect" ? brokenAccount(app) : null;
  if (broken && app.method === "oauth2" && (!broken.team || app.can_manage_team)) return { kind: "reconnect", account: broken.account };
  const teamBroke = broken?.team === true && !app.can_manage_team;
  if (app.scopes_allowed.includes("personal")) return { kind: "connect", scope: "personal", words: teamBroke ? "Connect your own" : "Connect", teamBroke };
  return app.can_manage_team ? { kind: "connect", scope: "team", words: "Connect for the team", teamBroke } : { kind: "ask" };
}
