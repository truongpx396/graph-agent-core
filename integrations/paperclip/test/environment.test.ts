// "Test environment".
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { testEnvironment } from "../src/environment.js";
import { COMPANY, type World, world } from "./support.js";

let w: World;
beforeEach(async () => {
  w = await world();
});
afterEach(() => w.stop());

const check = (env: Record<string, string | undefined> = { PAPERCLIP_AGENT_JWT_SECRET: "x" }) =>
  testEnvironment({ companyId: COMPANY, adapterType: "graph_agent_core", config: {} }, { ...w.dependencies.env, ...env });

const served = (...ids: string[]) => ({ json: { agents: ids.map((id) => ({ id })) } });

test("passes when the runtime takes the platform's token", async () => {
  w.runtime.reply("GET /health/ready", { json: { status: "ok" } });
  w.runtime.reply("GET /v1/runtime", served("support"));
  const result = await check();
  assert.equal(result.status, "pass");
  assert.equal(w.runtime.requests("GET /v1/runtime")[0]?.claims["sub"], "paperclip-environment-test");
});

test("says why a token was refused", async () => {
  w.runtime.reply("GET /health/ready", { json: { status: "ok" } });
  w.runtime.reply("GET /v1/runtime", { status: 403, json: { code: "tenant_not_listed", message: "no" } });
  const result = await check();
  assert.equal(result.status, "fail");
  assert.match(result.checks.map((row) => row.message).join(), /tenant_not_listed/);
});

test("fails on a domain the runtime does not serve, or a runtime that is not ready", async () => {
  w.runtime.reply("GET /health/ready", { status: 503, json: {} });
  w.runtime.reply("GET /v1/runtime", served("ecorp"));
  const codes = (await check()).checks.filter((row) => row.level === "error").map((row) => row.code);
  assert.deepEqual(codes, ["gac_ready", "gac_domain"]);
});

test("warns when Paperclip cannot sign run tokens", async () => {
  w.runtime.reply("GET /health/ready", { json: { status: "ok" } });
  w.runtime.reply("GET /v1/runtime", served("support"));
  assert.equal((await check({})).status, "warn");
});
