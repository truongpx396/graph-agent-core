// The operator's file, the agent's settings, and what Paperclip loads.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { CONFIG_ENV, ConfigError, loadSettings } from "../src/config.js";
import { paperclipBaseUrl } from "../src/paperclip.js";
import { responsibleUser, threadId } from "../src/token.js";
import { COMPANY, hostConfig, hostFile, keys, runToken } from "./support.js";

const { privatePem } = keys();

const load = (config: Record<string, unknown>, agent: Record<string, unknown> = {}, pem = privatePem, company = COMPANY) =>
  loadSettings(company, agent, { [CONFIG_ENV]: hostFile(config, pem) });

test("the company decides the tenant, and the agent only what its company may", async () => {
  const settings = await load(hostConfig("https://agents.example.com/"), { tenant: "south", apiUrl: "https://evil.example" });
  assert.equal(settings.apiUrl, "https://agents.example.com");
  assert.equal(settings.tenant, "north");
  assert.deepEqual([settings.domain, settings.approvals, settings.statusWhenAnswered, settings.timeoutSec], ["support", "ask", "done", 600]);
  // A form saved with its fields empty means the defaults.
  const empty = await load(hostConfig("https://a.example"), { domain: "", approvals: "", statusWhenAnswered: "", timeoutSec: "" });
  assert.deepEqual([empty.domain, empty.approvals, empty.timeoutSec], ["support", "ask", 600]);
});

test("a company that is not listed gets nothing", async () => {
  for (const company of ["company-2", "__proto__", "constructor"]) {
    await assert.rejects(load(hostConfig("https://a.example"), {}, privatePem, company), ConfigError);
  }
});

for (const [what, config, agent] of [
  ["plain http to another machine", hostConfig("http://agents.example.com"), {}],
  ["an address with a user in it", hostConfig("https://me:pw@agents.example.com"), {}],
  ["a key the file does not know", hostConfig("https://a.example", { api_urll: "x" }), {}],
  ["a tenant that could name a platform's", hostConfig("https://a.example", { companies: { [COMPANY]: { tenant: "a~b", domains: ["support"] } } }), {}],
  ["a bad platform name", hostConfig("https://a.example", { platform: "Paperclip!" }), {}],
  ["a domain the company was not given", hostConfig("https://a.example"), { domain: "ops" }],
  ["an unknown approvals setting", hostConfig("https://a.example"), { approvals: "auto" }],
  ["a time limit out of range", hostConfig("https://a.example"), { timeoutSec: 5 }],
] as const) {
  test(`refuses ${what}`, async () => {
    await assert.rejects(load(config, agent), ConfigError);
  });
}

test("asks which domain when a company has several", async () => {
  const two = hostConfig("https://a.example", { companies: { [COMPANY]: { tenant: "north", domains: ["support", "sales"] } } });
  await assert.rejects(load(two), /support, sales/);
  assert.equal((await load(two, { domain: "sales" })).domain, "sales");
});

test("refuses a short key, and never repeats what a key file holds", async () => {
  await assert.rejects(load(hostConfig("https://a.example"), {}, keys(1024).privatePem), /2048/);
  // Put together here, so that no file holds what a secret scanner would stop on.
  const edge = (end: string) => ["-----", end, " PRIVATE KEY", "-----"].join("");
  const marker = `${edge("BEGIN")}\nSECRETMARKER\n${edge("END")}\n`;
  await assert.rejects(load(hostConfig("https://a.example"), {}, marker), (error) => error instanceof ConfigError && !error.message.includes("SECRET"));
});

test("without the operator's file nothing runs", async () => {
  await assert.rejects(loadSettings(COMPANY, {}, {}), new RegExp(CONFIG_ENV));
});

test("finds Paperclip as Paperclip says to", () => {
  assert.equal(paperclipBaseUrl(null, {}), "http://localhost:3100");
  assert.equal(paperclipBaseUrl(null, { HOST: "0.0.0.0", PORT: "80" }), "http://localhost:80");
  assert.equal(paperclipBaseUrl(null, { PAPERCLIP_LISTEN_HOST: "::1" }), "http://[::1]:3100");
  assert.equal(paperclipBaseUrl(null, { PAPERCLIP_API_URL: "https://p.example/api/" }), "https://p.example");
  assert.equal(paperclipBaseUrl("http://paperclip:3100", { PAPERCLIP_API_URL: "https://p.example" }), "http://paperclip:3100");
});

test("reads the run's person, and tells conversations apart", () => {
  assert.equal(responsibleUser(runToken("user-a")), "user-a");
  assert.equal(responsibleUser(runToken(null)), null);
  assert.equal(responsibleUser("not-a-token"), null);
  const parts = { companyId: "c", agentId: "a", issueId: "i", user: "u", domain: "d" };
  const ids = new Set([threadId(parts), ...Object.keys(parts).map((name) => threadId({ ...parts, [name]: "other" }))]);
  assert.equal(ids.size, 6);
});

test("the package entry is what Paperclip loads", async () => {
  // Paperclip reads `exports["."].import` and calls `createServerAdapter()` on that module.
  const root = new URL("../../", import.meta.url);
  const manifest = JSON.parse(readFileSync(new URL("package.json", root), "utf8")) as { exports: { ".": { import: string } }; dependencies?: object };
  assert.equal(manifest.dependencies, undefined);
  const entry = (await import(new URL(manifest.exports["."].import, root).href)) as typeof import("../src/index.js");
  const adapter = entry.createServerAdapter();
  assert.equal(adapter.type, "graph_agent_core");
  assert.equal(adapter.supportsLocalAgentJwt, true);
  const fields = (await adapter.getConfigSchema!()).fields.map((field) => field.key);
  // The server, the key and the tenant are not among an agent's settings.
  assert.deepEqual(fields, ["domain", "approvals", "statusWhenAnswered", "timeoutSec"]);
});
