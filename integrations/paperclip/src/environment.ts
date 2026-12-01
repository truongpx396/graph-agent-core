// Paperclip's "Test environment": whether a run could work, without running one.
import type { AdapterEnvironmentCheck, AdapterEnvironmentTestContext, AdapterEnvironmentTestResult } from "@paperclipai/adapter-utils";

import { ConfigError, type Environment, loadSettings } from "./config.js";
import { Runtime, RuntimeRefused } from "./runtime.js";
import { signToken } from "./token.js";

/** Nobody: the name the test's one signed request is made under. */
const TEST_USER = "paperclip-environment-test";

export async function testEnvironment(ctx: AdapterEnvironmentTestContext, env: Environment): Promise<AdapterEnvironmentTestResult> {
  const checks: AdapterEnvironmentCheck[] = [];
  const add = (level: AdapterEnvironmentCheck["level"], code: string, message: string, hint?: string): void => {
    checks.push({ level, code, message, ...(hint ? { hint } : {}) });
  };
  const result = (): AdapterEnvironmentTestResult => ({
    adapterType: ctx.adapterType,
    status: checks.some((check) => check.level === "error") ? "fail" : checks.some((check) => check.level === "warn") ? "warn" : "pass",
    checks,
    testedAt: new Date().toISOString(),
  });

  let settings;
  try {
    settings = await loadSettings(ctx.companyId, ctx.config, env);
  } catch (error) {
    add("error", "gac_configuration", error instanceof ConfigError ? error.message : "the configuration could not be read");
    return result();
  }
  add("info", "gac_configuration", `Tenant ${settings.tenant}, domain ${settings.domain}, platform ${settings.platform}`);

  try {
    const health = await fetch(`${settings.apiUrl}/health/ready`, { signal: AbortSignal.timeout(10_000), redirect: "error" });
    if (health.ok) add("info", "gac_ready", "The runtime is ready");
    else add("error", "gac_ready", `The runtime is not ready: HTTP ${health.status}`);
  } catch {
    add("error", "gac_ready", `Nothing answered at ${settings.apiUrl}`);
    return result();
  }

  const { platform, audience, tenant, privateKey: key } = settings;
  const runtime = new Runtime({ apiUrl: settings.apiUrl, domain: settings.domain, token: () => signToken({ platform, audience, tenant, user: TEST_USER, key }) });
  try {
    const served = (await runtime.card()).agents.map((agent) => agent.id);
    if (served.includes(settings.domain)) add("info", "gac_signed_request", "The front door accepted the platform's token");
    else add("error", "gac_domain", `The runtime does not serve the domain ${settings.domain}; it serves: ${served.join(", ")}`);
  } catch (error) {
    add(
      "error",
      "gac_signed_request",
      error instanceof RuntimeRefused ? `The platform's token was refused: ${error.status} ${error.code}: ${error.message}` : "The signed request got no answer",
      "Check the registration in the front door: the platform's name, its public key, this tenant and this domain; and `audience`",
    );
  }

  if (!env["PAPERCLIP_AGENT_JWT_SECRET"] && !env["BETTER_AUTH_SECRET"]) {
    add("warn", "gac_run_token", "Paperclip has no secret to sign run tokens with, and runs will fail without one", "Set PAPERCLIP_AGENT_JWT_SECRET");
  }
  return result();
}
