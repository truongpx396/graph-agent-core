import { createPrivateKey, type KeyObject } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

/** Names the file the Paperclip host's operator writes: where the runtime is, the platform's key, and which tenant each company is. */
export const CONFIG_ENV = "GRAPH_AGENT_CORE_ADAPTER_CONFIG";

export class ConfigError extends Error {}

export type Environment = Record<string, string | undefined>;

/** What only the host operator decides. Never read from an agent's settings: whoever edits an agent could otherwise name another company's
 *  tenant, or send the platform's tokens to a server of their own. */
export interface HostSettings {
  apiUrl: string;
  audience: string;
  platform: string;
  privateKey: KeyObject;
  paperclipApiUrl: string | null;
  allowLocalTrusted: boolean;
  tenant: string;
  domains: string[];
}

export interface AgentSettings {
  domain: string;
  approvals: "ask" | "unattended";
  statusWhenAnswered: "done" | "leave";
  timeoutSec: number;
}

export type Settings = HostSettings & AgentSettings;

const HOST_KEYS = new Set(["api_url", "audience", "platform", "private_key_file", "paperclip_api_url", "allow_local_trusted", "companies"]);
const COMPANY_KEYS = new Set(["tenant", "domains"]);
const PLATFORM = /^[a-z][a-z0-9-]{0,31}$/;
const TENANT = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const DOMAIN = /^[A-Za-z0-9._-]{1,64}$/;
const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);

function record(value: unknown, what: string, keys?: Set<string>): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new ConfigError(`${what} must be an object`);
  const unknown = keys && Object.keys(value).find((key) => !keys.has(key));
  if (unknown) throw new ConfigError(`${what} has an unknown key: ${unknown}`);
  return value as Record<string, unknown>;
}

function text(value: unknown, what: string, pattern?: RegExp): string {
  if (typeof value !== "string" || value === "" || (pattern && !pattern.test(value))) {
    throw new ConfigError(`${what} is missing or not in the expected form`);
  }
  return value;
}

function address(value: unknown, what: string): URL {
  const raw = text(value, what);
  const url = URL.canParse(raw) ? new URL(raw) : null;
  if (!url || !["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new ConfigError(`${what} must be an http(s) address without a user, a query or a fragment`);
  }
  return url;
}

const withoutSlash = (value: string): string => value.replace(/\/+$/, "");

async function privateKey(file: string): Promise<KeyObject> {
  let key: KeyObject;
  try {
    key = createPrivateKey(await readFile(file, "utf8"));
  } catch {
    // The cause is not repeated: a parser's message may quote what it read.
    throw new ConfigError(`private_key_file could not be read as a PEM private key: ${file}`);
  }
  if (key.asymmetricKeyType !== "rsa" || (key.asymmetricKeyDetails?.modulusLength ?? 0) < 2048) {
    throw new ConfigError("the private key must be RSA of 2048 bits or more");
  }
  return key;
}

async function hostSettings(companyId: string, env: Environment): Promise<HostSettings> {
  const file = env[CONFIG_ENV];
  if (!file) throw new ConfigError(`set ${CONFIG_ENV} on the Paperclip server to the adapter's configuration file`);
  let parsed: unknown;
  try {
    parsed = JSON.parse(await readFile(file, "utf8"));
  } catch {
    throw new ConfigError(`${CONFIG_ENV} does not name a readable JSON file: ${file}`);
  }
  const host = record(parsed, "the configuration file", HOST_KEYS);

  const api = address(host["api_url"], "api_url");
  if (api.protocol === "http:" && !LOOPBACK.has(api.hostname)) throw new ConfigError("api_url must be https unless it is this machine");
  const apiUrl = withoutSlash(api.href);

  const companies = record(host["companies"], "companies");
  if (!Object.hasOwn(companies, companyId)) throw new ConfigError(`companies has no entry for this Paperclip company: ${companyId}`);
  const company = record(companies[companyId], `companies.${companyId}`, COMPANY_KEYS);
  const domains = company["domains"];
  if (!Array.isArray(domains) || domains.length === 0) throw new ConfigError("a company needs at least one domain");

  return {
    apiUrl,
    audience: host["audience"] === undefined ? apiUrl : text(host["audience"], "audience"),
    platform: text(host["platform"], "platform", PLATFORM),
    privateKey: await privateKey(path.resolve(path.dirname(file), text(host["private_key_file"], "private_key_file"))),
    paperclipApiUrl: host["paperclip_api_url"] === undefined ? null : withoutSlash(address(host["paperclip_api_url"], "paperclip_api_url").href),
    allowLocalTrusted: host["allow_local_trusted"] === true,
    tenant: text(company["tenant"], "tenant", TENANT),
    domains: domains.map((domain) => text(domain, "domains", DOMAIN)),
  };
}

function choice<T extends string>(value: unknown, what: string, allowed: readonly T[]): T {
  if (value === undefined || value === null || value === "") return allowed[0] as T;
  const found = allowed.find((option) => option === value);
  if (!found) throw new ConfigError(`${what} must be one of: ${allowed.join(", ")}`);
  return found;
}

/** The settings of one run. `agentConfig` is Paperclip's per-agent settings; keys this adapter does not know are Paperclip's own. */
export async function loadSettings(companyId: string, agentConfig: Record<string, unknown>, env: Environment): Promise<Settings> {
  const host = await hostSettings(companyId, env);
  const named = agentConfig["domain"];
  const domain = typeof named === "string" && named !== "" ? named : host.domains.length === 1 ? (host.domains[0] as string) : "";
  if (!host.domains.includes(domain)) throw new ConfigError(`set the agent's domain to one this company may use: ${host.domains.join(", ")}`);
  const seconds = Number(agentConfig["timeoutSec"] || 600);
  if (!Number.isFinite(seconds) || seconds < 10 || seconds > 3600) throw new ConfigError("timeoutSec must be from 10 to 3600");
  return {
    ...host,
    domain,
    approvals: choice(agentConfig["approvals"], "approvals", ["ask", "unattended"] as const),
    statusWhenAnswered: choice(agentConfig["statusWhenAnswered"], "statusWhenAnswered", ["done", "leave"] as const),
    timeoutSec: seconds,
  };
}
