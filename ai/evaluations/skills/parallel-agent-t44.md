# Development with Codex Proxy

Use an authenticated local Chat Completions proxy with demo data only. The
[revision evaluated in T43](parallel-agent-t43.md) is
marked non-commercial. Data retention equivalence with OpenRouter is unverified.
WorkAgentive never needs the account login token. Configure a separate proxy
key on the proxy and put that same key in `APP_CODEX_PROXY_API_KEY` in the ignored
root `.env`. Start the proxy separately and keep its listener private.

Run `make dev-codex` for a development session with Luna for both the main
agent and lightweight tasks. Use `make dev-codex APP_AI_MODEL=gpt-6.1-terra`
to try Terra for the main agent. The target uses the existing development
bootstrap and leaves the saved provider unchanged. For normal `make dev` and
Compose, set these values in the root `.env` alongside the proxy key.

```dotenv
APP_AI_PROVIDER=codex_proxy
APP_AI_MODEL=gpt-6-luna
APP_AI_SMALLER_LLM_MODEL=gpt-6-luna
APP_CODEX_PROXY_URL=http://127.0.0.1:8080/v1
APP_CODEX_PROXY_DOCKER_URL=http://host.docker.internal:8080/v1
```

Blank model IDs select Luna. Clear old hosted model IDs before switching.
Host runs accept HTTP on 127.0.0.1 or localhost, with an explicit port and
the path `/v1`. Containers can use host.docker.internal when that name resolves
and the proxy is reachable from the container. Keep the API and worker on the
same configuration. Restart both after a change and start a new conversation.
Saved turns keep their provider and model pins. Production rejects this provider.

Run a single live preview check from `ai` with the local key exported as
`T43_PROXY_KEY` and the port adjusted for your proxy. This consumes model quota.

```bash
.venv/bin/python -m evaluations.skills.ablation.parallel_t43 --live gpt-6-luna --port 8080
```

The SDK follows no redirects and performs no retries. The runtime retains
its bounded recovery policy on the same provider. Check the local URL and
key for connection or authentication errors. On HTTP 429 check the account
quota. No request switches automatically to OpenRouter. For a deliberate
rollback, restore the provider, model IDs and key for the desired route.

Worker INFO logs include model, latency in milliseconds, input and output
tokens and estimated Standard credits. Estimates use the T43 assumptions
and count cached tokens at full price. They are separate from USD charges.
The gateway rejects missing token counts, reported model mismatches and
responses above a requested output limit before returning a decision.
A proxy that ignores the limit may still consume the extra quota.

## T44 worker regression on 1 January 2027

[Five redacted worker receipts](parallel-agent-t44.jsonl) record one Luna run
per question on a separate copy of the T43 demo database. The prompts,
Orchestrator v24, Work 1.7.0 and task data matched [T43](parallel-agent-t43.md).
Cases 3 and 4 share a conversation. The worker used the new provider and
made real HTTP requests to a temporary loopback server. It used the same
isolated proxy handler and HTTPX upstream transport as T43. This exercise
excluded the native TLS addon and long-running server operation. The test
server and database copy were removed afterwards.

| Case | T43 Luna | T44 Luna | Wall time | Evidence from the published answer |
|---|---|---|---:|---|
| Project comparison | Pass | Pass | 59.818 s | Both project tables matched. Work runs overlapped for 17.575 s. |
| Sandbox risk | Partial | Partial | 72.840 s | Recognized stale risk and named five of six successors. Missed payment history. |
| Project review | Pass | Partial | 89.589 s | Correct priorities and status counts. Omitted the reconciliation chain and gave inconsistent guidance about the simulator path. |
| Five-day delay | Pass | Pass | 84.437 s | Read dependencies again, identified one direct and five indirect successors and qualified the schedule impact. |
| Missing project | Pass | Pass | 8.933 s | Reported the scope of the unsuccessful search and requested clarification. |

All five turns published answers. Manual review found three fully correct and
two partial results. The sample is too small to attribute the change to the
provider integration. Across 34 model calls, 249,643 input and 8,170 output
tokens matched settled usage. The estimated cost was 0.7262325 credits.
Median latency was 5.233 s per model call and 72.840 s per user turn.
These figures exclude separate checks of the main and lightweight structured
gateways and SSE preview. All three returned the expected 75 percent. The
temporary transport buffered upstream responses, so time to first token
remains unmeasured. The gateway also passed an offline regression for an SDK
variant exposing the final counts only in response metadata.

From `ai`, audit the saved usage and exercise both gateway paths offline.

```bash
.venv/bin/python -m pytest -q tests/test_parallel_t44.py tests/test_codex_proxy.py tests/test_parallel_t43.py
```
