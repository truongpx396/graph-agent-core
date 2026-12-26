import { createHash, type KeyObject, sign } from "node:crypto";

/** What the front door takes as a platform's user (specs/025-agent-runtime-contract/contracts/platform-token.md). */
export const USER_ID = /^[A-Za-z0-9._@:|=+-]{1,128}$/;

const TOKEN_SECONDS = 120;

export interface TokenClaims {
  platform: string;
  audience: string;
  tenant: string;
  user: string;
  key: KeyObject;
}

const encode = (value: object): string => Buffer.from(JSON.stringify(value)).toString("base64url");

/** A short RS256 token saying which of the platform's users a request is for. */
export function signToken({ platform, audience, tenant, user, key }: TokenClaims, nowMs = Date.now()): string {
  const issued = Math.floor(nowMs / 1000);
  const claims = { iss: platform, aud: audience, tenant, sub: user, iat: issued, exp: issued + TOKEN_SECONDS };
  const unsigned = `${encode({ alg: "RS256", typ: "JWT" })}.${encode(claims)}`;
  return `${unsigned}.${sign("sha256", Buffer.from(unsigned), key).toString("base64url")}`;
}

/** The person Paperclip says a run is for, from the run's own token. The token is not verified here: Paperclip made it for this run and
 *  handed it to this process, so it is as trustworthy as the rest of the run. */
export function responsibleUser(runToken: string): string | null {
  try {
    const claims = JSON.parse(Buffer.from(runToken.split(".")[1] ?? "", "base64url").toString("utf8")) as Record<string, unknown>;
    const user = claims["responsible_user_id"];
    return typeof user === "string" && user !== "" ? user : null;
  } catch {
    return null;
  }
}

/** One conversation for each company, agent, task, person and domain: nobody is sent into a conversation that is another's. */
export function threadId(parts: { companyId: string; agentId: string; issueId: string; user: string; domain: string }): string {
  const named = JSON.stringify([parts.companyId, parts.agentId, parts.issueId, parts.user, parts.domain]);
  return `pc-${createHash("sha256").update(named).digest("hex")}`;
}
