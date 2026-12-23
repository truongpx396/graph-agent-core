"""A real-gateway check that needs no model, key or database: the PINNED LiteLLM image, the shipped dev config
and a stub model backend.

    make gateway-check        # Docker, one throwaway container, about a minute; not part of `make test`

It checks what the app's design rests on and a mock can't show:
1. the shipped dev config loads in the pinned image, and `/model/info` prices every alias in a way the app's
   own parser accepts;
2. a chat call is priced by the gateway: `x-litellm-response-cost` equals the stub's token counts times the
   configured price;
3. NOTHING identifying reaches the model backend, on the Ollama route, the Gemini one and an OpenAI-compatible one: not the
   end user (`user`), tenant, principal or conversation. The end user is readable on purpose
   (`gateway.end_user_id`: `tenant:<tenant>/user:<principal>`), which is safe only while the gateway keeps it
   to itself. That is a property of LiteLLM, not of this code, hence the check and why the image is pinned by
   digest; run it whenever the digest is bumped (deploy/README.md, "Bumping the LiteLLM image");
4. an alias with backup keys walks them in `order`: with the first keys refused (429) the next one answers, and with every key
   refused the alias's `fallbacks` answers, or a 429 comes back. The last of `chat` and `chat-medium` is Groq's, behind the Google keys. A reply that is not
   streamed names who answered in `x-litellm-model-group` and, as `gemini/..` or `groq/..`, in `x-litellm-model-name` (`gateway_model.py` rests on both: a backup key
   is the alias, the fallback and the Groq layer are not). Asked STREAMED, as the app asks, with Google's daily-quota wording, whose
   retry delay contains "403": unpatched, LiteLLM reads that as a 403 and tries nothing else. Also LiteLLM behaviour, not this code's,
   so the dev stack's patches (deploy/dev/litellm-patches) are mounted as `make up` mounts them.

Only the model backend is faked (and only the host in each `api_base` rewritten). It can't show budget
enforcement, spend-log or Langfuse fields, which need LiteLLM's database. Exit 0 every check passed, 1 a check
failed, 2 it could not run.
"""
import copy
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import httpx
import yaml

from app.bootstrap import wire

REPO = Path(__file__).resolve().parents[2]
DEV_CONFIG = REPO / "deploy/dev/litellm-config.yaml"
DEV_COMPOSE = REPO / "deploy/dev/infra.yml"
PATCHES = REPO / "deploy/dev/litellm-patches"  # on PYTHONPATH in the dev stack's gateway
# What Google answers a spent daily quota with, as far as it matters here: LiteLLM matches on this text, and "340370076" contains "403".
QUOTA_REFUSAL = "You exceeded your current quota. Please retry in 19h40m15.340370076s."
STUB_PORT, GATEWAY_PORT = 18911, 18912
# A key that answered 429 is skipped for LiteLLM's cooldown (5 s by default). While it is, the order fallback finds no deployment of the order it targets and picks among ALL the healthy
# ones, so Groq (order 4) can answer before an untried Google key (measured on the pinned image: Groq answered over BACKUP2 in about one walk in two). Each step therefore starts after it.
COOLDOWN_SECONDS = 6
MASTER = "sk-anything"  # the dev config's own master key, committed
STUB_TOKENS = (10, 20)  # the prompt and completion tokens the stub reports
COMPAT = "chat-openai-compat"  # an extra alias shaped like production's (and Gemini's compatibility endpoint): an OpenAI-compatible route
# Identifying values the check sends and then looks for on the backend's side of the gateway.
TENANT, PRINCIPAL, THREAD = "acme-check", "alice-check@example.com", "thread-gateway-check-7731"


def pinned_image() -> str:
    """The image `make up` runs, exactly as the dev compose file pins it."""
    return str(yaml.safe_load(DEV_COMPOSE.read_text(encoding="utf-8"))["services"]["litellm"]["image"])


def build_config(dev: dict[str, Any], host: str, port: int) -> dict[str, Any]:
    """The dev config with every model backend pointed at the stub, the Langfuse callbacks (a server of their own) dropped, and one
    OpenAI-compatible alias added. Nothing else is touched: it is the shipped file the gateway reads."""
    config = copy.deepcopy(dev)
    for entry in config["model_list"]:
        entry["litellm_params"]["api_base"] = f"http://{host}:{port}"
    config["model_list"].append(
        {
            "model_name": COMPAT,
            "litellm_params": {"model": "openai/stub-model", "api_base": f"http://{host}:{port}/v1", "api_key": "sk-stub"},
            "model_info": {"input_cost_per_token": 0.000001, "output_cost_per_token": 0.000002},
        }
    )
    for key in ("success_callback", "failure_callback"):
        config["litellm_settings"].pop(key, None)
    return config


def key_variables(config: dict[str, Any]) -> list[str]:
    """Every environment variable a deployment reads its API key from, so each can be handed a stub key of its own."""
    keys = [str(e["litellm_params"].get("api_key", "")) for e in config["model_list"]]
    return sorted({key.removeprefix("os.environ/") for key in keys if key.startswith("os.environ/")})


def backup_keys(config: dict[str, Any]) -> dict[str, list[str]]:
    """Each alias with more than one deployment -> the key variables in the order the gateway should try them."""
    deployments: dict[str, list[dict[str, Any]]] = {}
    for entry in config["model_list"]:
        deployments.setdefault(entry["model_name"], []).append(entry["litellm_params"])
    return {
        alias: [str(p["api_key"]).removeprefix("os.environ/") for p in sorted(group, key=lambda p: p["order"])]
        for alias, group in deployments.items()
        if len(group) > 1
    }


def stub_key(variable: str) -> str:
    return f"stub-{variable.lower()}"


def check_backup_keys(config: dict[str, Any], call: Any) -> list[str]:
    """Refuse the first key, then the first two, then all of them, and see which one answered. `call(alias, stream)` posts one chat request."""
    failures: list[str] = []
    falls_back = {alias for entry in config["litellm_settings"].get("fallbacks", []) for alias in entry}
    for alias, variables in backup_keys(config).items():
        for refused in range(1, len(variables) + 1):
            time.sleep(COOLDOWN_SECONDS)
            _Stub.refused = {stub_key(v) for v in variables[:refused]}
            _Stub.seen.clear()
            response = call(alias, True)
            reached: dict[str, Any] = _Stub.seen[-1] if _Stub.seen else {"path": "nothing", "headers": {}}
            if refused < len(variables):
                expected = variables[refused]
                ok = response.status_code == 200 and _credential(reached["headers"]) == stub_key(expected)
            else:
                expected = "the fallback" if alias in falls_back else "an error"
                ok = response.status_code == 200 and reached["path"].startswith("/api/chat") if alias in falls_back else response.status_code == 429
            group = answered_by = answer = None
            if ok and (refused < len(variables) or alias in falls_back):
                answer = call(alias, False)
                group = answer.headers.get("x-litellm-model-group")  # what gateway_model.py reads to refuse a fallback's answer
                answered_by = answer.headers.get("x-litellm-model-name")  # and the deployment, which it reads to refuse the last layer's (Groq's) as the alias's own
                ok = group == alias if refused < len(variables) else group not in (None, alias)
                if refused < len(variables):
                    ok = ok and (answered_by or "").partition("/")[0] == ("groq" if expected.startswith("GROQ") else "gemini")
            print(f"{alias:<19} {refused} key(s) refused -> {expected:<24} {'ok' if ok else 'FAILED'}")
            if not ok:
                paths = [(seen["path"].split("?")[0], _credential(seen["headers"])) for seen in _Stub.seen]
                again = f"{answer.status_code} {answer.text[:300]!r}" if answer else None
                failures.append(f"{alias}: with {refused} key(s) refused, expected {expected}; got {response.status_code} from {reached['path']}, group {group}, deployment {answered_by}; the stub saw {paths}; the gateway said {response.text[:300]!r}; asked again without streaming: {again}")
    _Stub.refused = set()
    return failures


def leaks(seen: dict[str, Any], needles: list[str]) -> list[str]:
    """Which of `needles` appear anywhere in what the backend received (body or headers)."""
    wire = json.dumps({"body": seen["body"], "headers": seen["headers"]})
    return [needle for needle in needles if needle in wire]


def _credential(headers: dict[str, str]) -> str:
    """The API key a request carried: Google's own header, or the bearer token an OpenAI-compatible host (Groq) is sent."""
    return headers.get("x-goog-api-key") or headers.get("authorization", "").removeprefix("Bearer ")


class _Stub(BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, Any]]] = []
    refused: ClassVar[set[str]] = set()  # API keys the stub answers 429 to

    def do_POST(self) -> None:  # http.server's name
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        headers = {k.lower(): v for k, v in self.headers.items()}
        type(self).seen.append({"path": self.path, "body": body, "headers": headers})
        prompt, completion = STUB_TOKENS
        status = 200
        reply: dict[str, Any]
        if _credential(headers) in type(self).refused:
            status, reply = 429, {"error": {"code": 429, "message": QUOTA_REFUSAL, "status": "RESOURCE_EXHAUSTED"}}
        elif self.path.startswith("/api/chat"):  # Ollama
            reply = {"model": body.get("model"), "created_at": "2026-01-01T00:00:00Z", "message": {"role": "assistant", "content": "hello"}, "done": True, "done_reason": "stop", "prompt_eval_count": prompt, "eval_count": completion}
        elif "generatecontent" in self.path.lower():  # Google AI Studio (`gemini/` aliases), streamed or not
            reply = {"candidates": [{"content": {"role": "model", "parts": [{"text": "hello"}]}, "finishReason": "STOP", "index": 0}], "modelVersion": "stub",
                     "usageMetadata": {"promptTokenCount": prompt, "candidatesTokenCount": completion, "totalTokenCount": prompt + completion}}
        else:  # OpenAI-compatible
            reply = {"id": "chatcmpl-stub", "object": "chat.completion", "created": 0, "model": body.get("model"), "service_tier": "on_demand", "choices": [{"index": 0, "message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}}
        streamed = status == 200 and "streamGenerateContent" in self.path
        data = f"data: {json.dumps(reply)}\n\n".encode() if streamed else json.dumps(reply).encode()
        if status == 200 and body.get("stream") and "choices" in reply:
            # An OpenAI-compatible host (Groq) asked STREAMED answers in chunks, the last carrying the usage: a plain JSON body is a failed call, repeated nine times.
            chunk = {"id": reply["id"], "object": "chat.completion.chunk", "created": 0, "model": reply["model"]}
            chunks = [
                {**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "hello"}, "finish_reason": None}]},
                {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": reply["usage"]},
            ]
            data = ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()
            streamed = True
        self.send_response(status)
        self.send_header("content-type", "text/event-stream" if streamed else "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:
        pass


def main() -> int:
    wire()
    docker = shutil.which("docker") or "/usr/local/bin/docker"
    if not Path(docker).exists():
        print("error: Docker is needed (one throwaway container of the pinned LiteLLM image)", file=sys.stderr)
        return 2
    from app.agent.cost.pricing import parse_model_info
    from app.core import gateway

    dev = yaml.safe_load(DEV_CONFIG.read_text(encoding="utf-8"))
    prices: dict[str, Any] = {COMPAT: {"input_cost_per_token": 0.000001, "output_cost_per_token": 0.000002}}
    for entry in dev["model_list"]:
        prices.setdefault(entry["model_name"], entry["model_info"])  # the FIRST deployment of an alias answers when nothing fails: a last layer (Groq) has a price of its own
    # The container reaches the stub through the host. Docker Desktop answers `host.docker.internal` itself; `--add-host` makes Linux do the same.
    # The stub therefore listens on every interface, which is harmless here: it answers one canned reply and records what it was sent.
    server = ThreadingHTTPServer(("0.0.0.0", STUB_PORT), _Stub)  # see above
    threading.Thread(target=server.serve_forever, daemon=True).start()
    name = f"gateway-check-{STUB_PORT}"
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        config_path = Path(scratch) / "config.yaml"
        config_path.write_text(yaml.safe_dump(build_config(dev, "host.docker.internal", STUB_PORT), sort_keys=False), encoding="utf-8")
        config_path.chmod(0o644)  # the container's user must be able to read it, and the directory (mkdtemp is 0700, which a Linux bind mount honours)
        Path(scratch).chmod(0o755)
        subprocess.run([docker, "rm", "-f", name], capture_output=True)
        # The `gemini/` aliases need a key to build a request; these are made up and only ever reach the stub.
        stub_keys = [arg for variable in key_variables(dev) for arg in ("-e", f"{variable}={stub_key(variable)}")]
        started = subprocess.run(
            [docker, "run", "-d", "--rm", "--name", name, "--add-host", "host.docker.internal:host-gateway", "-p", f"127.0.0.1:{GATEWAY_PORT}:4000",
             "-v", f"{config_path}:/app/config.yaml:ro", "-v", f"{PATCHES}:/app/patches:ro", "-e", "PYTHONPATH=/app/patches",
             "-e", f"LITELLM_MASTER_KEY={MASTER}", *stub_keys,
             pinned_image(), "--config", "/app/config.yaml", "--port", "4000"],
            capture_output=True, text=True,
        )
        if started.returncode != 0:
            print(f"error: could not start the gateway image: {started.stderr.strip()[:300]}", file=sys.stderr)
            return 2
        base, auth = f"http://127.0.0.1:{GATEWAY_PORT}", {"Authorization": f"Bearer {MASTER}"}
        try:
            for _ in range(120):
                try:
                    if httpx.get(f"{base}/health/liveliness", timeout=2).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(1)
            else:
                logs = subprocess.run([docker, "logs", "--tail", "30", name], capture_output=True, text=True)
                print("error: the gateway did not come up; its last log lines:\n" + (logs.stdout + logs.stderr)[-2500:], file=sys.stderr)
                return 2

            # 1. every alias priced, as the app reads it
            info = httpx.get(f"{base}/model/info", headers=auth, timeout=20).json()["data"]
            parsed = parse_model_info(info)
            for alias, price in parsed.items():  # per alias: one with backup keys has several entries in `info`
                print(f"{alias:<19} {'PRICED' if price else 'UNPRICED'}")
                if price is None:
                    failures.append(f"{alias} is unpriced in /model/info")

            # 2 + 3. a call carrying exactly what the app sends, to each route
            ctx = {"tenant": TENANT, "principal": PRINCIPAL, "claims": {}}
            identity = gateway.identity_from_config({"configurable": {"ctx": ctx, "thread_id": THREAD}})
            wire_extras = {"user": identity["user"], **identity["extra_body"]}  # what the OpenAI SDK puts at the top of the request body
            needles = [identity["user"], TENANT, PRINCIPAL, THREAD, "litellm_session_id", "session_id", "metadata"]
            for alias in ("chat", "chat-medium", "chat-strong", COMPAT):
                _Stub.seen.clear()
                response = httpx.post(f"{base}/v1/chat/completions", headers=auth, json={"model": alias, "messages": [{"role": "user", "content": "hi"}], **wire_extras}, timeout=60)
                if response.status_code != 200 or not _Stub.seen:
                    failures.append(f"{alias}: the call failed ({response.status_code}) {response.text[:160]}")
                    continue
                backend = _Stub.seen[-1]
                found = leaks(backend, needles)
                expected = STUB_TOKENS[0] * prices[alias]["input_cost_per_token"] + STUB_TOKENS[1] * prices[alias]["output_cost_per_token"]
                cost = response.headers.get("x-litellm-response-cost")
                print(f"{alias:<19} {backend['path']:<22} cost={cost} (expected {expected:.3g})  reached the backend: {found or 'nothing identifying'}")
                failures += [f"{alias}: the backend received {needle!r}" for needle in found]
                if "user" in backend["body"]:
                    failures.append(f"{alias}: the backend received a `user` field")
                if cost is None or not math.isclose(float(cost), expected, rel_tol=1e-6):
                    failures.append(f"{alias}: the gateway priced the call at {cost!r}, expected {expected}")

            # 4. backup keys, in order
            def ask(alias: str, stream: bool) -> httpx.Response:
                return httpx.post(f"{base}/v1/chat/completions", headers=auth, json={"model": alias, "stream": stream, "messages": [{"role": "user", "content": "hi"}]}, timeout=60)

            failures += check_backup_keys(dev, ask)
        finally:
            subprocess.run([docker, "rm", "-f", name], capture_output=True)
            server.shutdown()
    print("\nFAILED:" if failures else "\nall checks passed")
    for failure in failures:
        print(f"  {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
