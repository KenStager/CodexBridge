# Codex CLI ↔ Azure OpenAI — Keyless Entra Auth: Research Findings & Build Plan

## Context

The user's Azure OpenAI resource has API-key authentication disabled; only Microsoft Entra ID (RBAC) is permitted. OpenAI's Codex CLI is the target dev tool. The brief hypothesized that a local proxy using `DefaultAzureCredential` would be required because Codex CLI was assumed to be API-key-only.

Primary-source research (April 2026), including direct inspection of the openai/codex source tree, substantively invalidates that assumption. Codex CLI already ships the mechanism needed. A bridge is a narrow contingency, not a planned deliverable.

---

## 1. Research findings

### Confirmed from Codex source code (April 2026, `main` branch)

| Claim | Evidence |
|---|---|
| `auth.command` stdout is placed into `Authorization: Bearer <token>`. Header is hardcoded; no `api-key` code path; not configurable. | `codex-rs/model-provider/src/bearer_auth_provider.rs` |
| Built-in providers are exactly `openai`, `amazon_bedrock`, `ollama`, `lmstudio`. There is **no** built-in `azure` provider. A user-defined `[model_providers.*]` entry receives no special casing (other than Bedrock's SigV4 branch). | `codex-rs/model-provider-info/src/lib.rs` |
| No hostname allowlist or blocklist on `base_url`. Issue #4278's historical Azure-hostname rejection is not present in current source. Any HTTPS URL is accepted. | `codex-rs/config/src/host_name.rs`, `codex-rs/config/src/cloud_requirements.rs` |
| Codex consumes SSE (`Accept: text/event-stream`); stateless, no cookies. | `codex-rs/codex-api/src/endpoint/responses.rs`, `codex-rs/codex-api/src/sse/responses.rs` |
| Outbound headers include a `x-codex-*` family (`x-codex-installation-id`, `x-codex-turn-state`, `x-codex-turn-metadata`, `x-codex-parent-thread-id`, `x-codex-window-id`), `x-client-request-id`, optional `x-openai-subagent`, `x-openai-memgen-request`, and `OpenAI-Beta: responses_websockets=...` on WebSocket paths. | `codex-rs/core/src/client.rs`, `codex-rs/codex-api/src/requests/headers.rs` |
| `auth` (command-backed) is mutually exclusive with `env_key`, `experimental_bearer_token`, `requires_openai_auth`. Fields: `command`, `args`, `cwd`, `timeout_ms` (default 5000), `refresh_interval_ms` (default 300000). | developers.openai.com/codex/config-reference |

### Confirmed from Microsoft Learn

| Claim | Source |
|---|---|
| `Cognitive Services OpenAI User` role is required for inference via Entra ID. Contributor-level Cognitive Services roles do **not** grant inference. | learn.microsoft.com/.../ai-foundry/openai/how-to/role-based-access-control |
| `properties.disableLocalAuth: true` disables api-keys; Entra bearer calls still work. Custom subdomain required (default for Foundry-provisioned resources). | learn.microsoft.com/.../ai-services/disable-local-auth; managed-identity how-to |
| `POST https://<res>.openai.azure.com/openai/v1/responses` is supported with `Authorization: Bearer <entra-token>`; no `?api-version=` query. | learn.microsoft.com/.../foundry/openai/how-to/codex; managed-identity how-to Python sample |
| `gpt-5-codex`, `gpt-5.1-codex(-mini/-max)`, `gpt-5.2-codex`, `gpt-5.3-codex` are GA in Global Standard across many regions, no allowlist gating. | learn.microsoft.com/.../foundry/foundry-models/concepts/models-sold-directly-by-azure |
| Scope for `az account get-access-token`: `--resource https://cognitiveservices.azure.com` (MSAL appends `.default`). Newer Foundry Python samples use `https://ai.azure.com/.default`; both are accepted by the data-plane. Prefer `cognitiveservices.azure.com` as the stable form. | MS Learn Foundry samples (April 2026); Azure.AI.OpenAI .NET README |
| Microsoft's Codex guide states "Entra ID support is currently not available for Codex." This refers to native first-class Codex integration, not the `auth.command` workaround (which is an OpenAI-side feature, not documented by Microsoft). | learn.microsoft.com/.../foundry/openai/how-to/codex (2026-04-14) |
| Upstream Codex issue #9083 (native Entra client-credentials) closed as **not planned**; issue #15189 closed by PR #16288 (this is the `auth.command` mechanism); issue #8732 (open) requests `DefaultAzureCredential` support and implicitly confirms `auth.command` as the sanctioned workaround. | github.com/openai/codex issues 9083, 15189, 8732 |

### Remaining empirical confirmation (Phase 0 step 1)

The sole item not confirmed from source or docs: **Azure must silently ignore the `x-codex-*` header family**. Standard HTTP behavior is to ignore unrecognized headers; Azure is not documented to enforce a header allowlist. If an APIM-in-front-of-Foundry setup did enforce one, Phase 0 would fail with 400s, and the contingency proxy (§2) strips those headers. This is the one empirical check; everything else is verified.

---

## 2. Recommended architecture

### Phase 0 — Primary implementation: direct `auth.command` path

Configure Codex CLI to shell out to the Azure CLI for a bearer token and point it at the Azure OpenAI `/openai/v1` endpoint directly. Source-code analysis confirms the three previously-hypothetical blockers are resolved (token header format, URL validation, built-in provider collision); this is the expected solution, not a speculative spike.

`~/.codex/config.toml`:

```toml
model = "YOUR_DEPLOYMENT_NAME"             # MUST be the Azure deployment name, not the catalog model name
model_provider = "azure_entra"
model_reasoning_effort = "medium"

[model_providers.azure_entra]
name = "Azure OpenAI (Entra)"
base_url = "https://YOUR_RESOURCE.openai.azure.com/openai/v1"
wire_api = "responses"

[model_providers.azure_entra.auth]
command = "az"
args = [
  "account", "get-access-token",
  "--resource", "https://cognitiveservices.azure.com",
  "--query", "accessToken",
  "-o", "tsv",
]
timeout_ms = 10000
refresh_interval_ms = 1800000
```

**Deployment name vs. model name.** On Azure OpenAI, the `model` field in the request body routes by **deployment name**. Set this to the exact name you gave the deployment in Azure Foundry (e.g., `codex-prod`), not the catalog model name (`gpt-5-codex`) — unless your deployment happens to share that name. A mismatch returns 404 with a generic error and is easy to miss.

**`refresh_interval_ms = 1800000` (30 min).** The 300 000 ms default would invoke `az account get-access-token` twelve times per hour. Entra tokens last 60–90 min; 30 min keeps a 30–60 min safety margin while limiting `az` invocations to two per hour.

**`model_provider = "azure_entra"`.** Codex has no built-in `azure` provider (built-ins are only `openai`, `amazon_bedrock`, `ollama`, `lmstudio`), so any label works. `azure_entra` is self-documenting and avoids collision if OpenAI later adds native Azure support. *(Evidence: `codex-rs/model-provider-info/src/lib.rs`.)*

**Prereqs:** `az login`; `Cognitive Services OpenAI User` role on the Foundry/OpenAI resource for the signed-in principal; deployment created and named.

**Exit criteria:**
- ✅ `codex "hello, write a python one-liner"` completes with streamed output.
- ✅ Network capture (mitmproxy or tcpdump+TLS) shows `Authorization: Bearer ey…` on requests to Azure and no 400/401 responses.
- ✅ Idle >30 min, send a second prompt — token refresh works, no 401.

If all three pass → **Phase 0 is the solution**. Proceed to M1a (setup docs). No bridge required.

If any fail → identify the specific failure mode before building anything. The only plausible failure is Azure rejecting `x-codex-*` headers (see Contingency below).

### Contingency — Thin header-sanitizer proxy (only if Phase 0 fails)

The sole plausible residual failure is Azure rejecting Codex's `x-codex-*` header family. If that occurs, a thin local proxy strips those headers. No full application framework required.

```
Codex CLI ──HTTP── 127.0.0.1:8787 (proxy) ──HTTPS── <res>.openai.azure.com/openai/v1
```

Required behaviors:
1. Strip `x-codex-*`, `x-stainless-*`, `api-key`, and inbound `Authorization` from outbound requests.
2. Acquire Entra token via `az account get-access-token` (or `AzureCliCredential` in-process); cache by expiry minus 120s.
3. Inject `Authorization: Bearer <token>` on the forwarded request.
4. Stream response bytes verbatim (SSE pass-through); do not buffer.

Recommended implementation: a mitmproxy inline addon (~40 lines) or a ~100-line Python async script using `httpx` + `anyio`. Bind to `127.0.0.1` only. Never log token values, auth headers, or request bodies. Use `AzureCliCredential` directly (not raw `DefaultAzureCredential`) to keep the token source deterministic for debugging.

Codex-side config when the contingency fires:

```toml
[model_providers.azure_bridge]
name = "Azure OpenAI (local bridge)"
base_url = "http://127.0.0.1:8787/openai/v1"
wire_api = "responses"
```

Validate: `curl -N http://127.0.0.1:8787/openai/v1/responses` streams SSE; mitmproxy/tcpdump confirms `Authorization: Bearer ey…` leaves the proxy toward Azure and `x-codex-*` headers are absent.

---

## 3. Security posture

### Phase 0 (no bridge)
- No net-new attack surface. `az` CLI on the developer's machine is already the Entra credential source for every azure-identity-using tool.
- Tokens never touch disk via our code. Azure CLI's MSAL cache (`~/.azure`) is the only persistence; standard MSAL protections apply.
- No shared secret leaves the machine.

### Contingency proxy
- Bind `127.0.0.1` only.
- No on-disk state.
- Logging allowed: method, path, upstream host, status, latency, token expiry timestamp, credential class used. Logging forbidden by default: tokens, any `Authorization` header value, request/response bodies, any payload content.
- Supply chain: pin `httpx`, `mitmproxy` (or `anyio`), and `azure-identity` if used in-process.

### Future hosted variant (out of scope)
If this evolves into a shared internal service, replace `az` / `AzureCliCredential` with a **user-assigned Managed Identity**, front it with API Management, authenticate callers via Entra (not shared secrets), and ship logs to a central sink. Explicitly not part of this plan.

---

## 4. Milestones

| # | Deliverable | Effort | Gate |
|---|---|---|---|
| M0 | Verify RBAC (`az role assignment list`), confirm `az account get-access-token --resource https://cognitiveservices.azure.com` returns a token, confirm the deployment exists and `az cognitiveservices account deployment list` shows it. | 15 min | az works |
| M1 | Write Phase 0 `config.toml`; run `codex "hello"` end-to-end; capture one streamed and one non-streamed request with mitmproxy. | 15–45 min | decision point |
| M1a | **If M1 passes** → write `docs/keyless-codex-setup.md` covering RBAC, `az login`, config.toml, validation curl, and troubleshooting. **Done.** | 30 min | — |
| MC | **Contingency only** (if M1 fails): mitmproxy inline addon or ~100-line Python async proxy; validate streaming and header stripping. | 2–3 h | `codex` streaming works via proxy |

**Expected total cost**: M0 + M1 + M1a ≈ 1 hour (Phase 0 succeeds; ~85–90% confidence based on source-code confirmation of all non-empirical blockers). Contingency adds ~3 hours.

---

## 5. Validation plan

### Phase 0
1. `az account show` — confirm tenant/subscription.
2. `az role assignment list --assignee <upn> --scope /subscriptions/…/resourceGroups/…/providers/Microsoft.CognitiveServices/accounts/<res>` — expect `Cognitive Services OpenAI User`.
3. `TOKEN=$(az account get-access-token --resource https://cognitiveservices.azure.com --query accessToken -o tsv)` then `curl -sS -X POST https://<res>.openai.azure.com/openai/v1/responses -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"model":"YOUR_DEPLOYMENT_NAME","input":"ping"}'` — expect 200. This confirms the deployment name and scope before Codex runs.
4. `codex "write hello world in python"` with the Phase 0 config.toml — must stream tokens and exit cleanly.
5. Leave session idle >30 min, send a second prompt — must not 401.
6. (Optional) `mitmproxy` or `tcpdump` inspection to verify `Authorization: Bearer` is the outbound header and no api-key is sent.

### Contingency
Same as above but `base_url = http://127.0.0.1:8787/openai/v1`. Additionally:
- `curl http://127.0.0.1:8787/healthz` → 200 (if you implement one).
- mitmproxy on the bridge's upstream socket shows `x-codex-*` stripped and `Authorization: Bearer ey…` added.

---

## 6. Open questions / risks

1. **`x-codex-*` header acceptance by Azure** *(primary remaining risk)*: Azure is expected to ignore unknown headers per standard HTTP behavior, but this is not documented. The Phase 0 network capture confirms it; the contingency proxy fixes it if it fails.
2. **Deployment name vs. model name**: the `model` field routes by Azure deployment name, not catalog name. A mismatch returns a silent 404. The validation curl (step 3) catches this.
3. **Microsoft's "Entra ID not supported" statement**: refers to native first-class integration, not the OpenAI-side `auth.command` mechanism. Codex issue #8732 (open) confirms the gap and implicitly endorses `auth.command` as today's workaround. Low risk.
4. **Codex CLI version**: `auth.command` requires a Codex CLI build that includes PR #16288. Confirm with `codex --version` and update if older.
5. **`ai.azure.com` vs `cognitiveservices.azure.com` scope drift**: if Microsoft later deprecates `cognitiveservices.azure.com` for Foundry, the token is acquired but Azure returns 401. Swap `--resource` to `https://ai.azure.com` and retry. Monitor, don't pre-optimize.
6. **Enterprise policy**: some orgs forbid localhost proxies that hold Entra tokens in memory. Raise before moving to MC.

---

## 7. Final recommendation

**Phase 0 is the primary solution.** Source-code analysis confirms all three previously-hypothetical blockers: `auth.command` emits `Authorization: Bearer` (not `api-key`); Codex has no built-in `azure` provider to conflict with; hostname validation does not reject Azure URLs. The only remaining empirical question is whether Azure silently ignores `x-codex-*` headers — standard HTTP behavior that is highly unlikely to fail in practice. Microsoft's "Entra ID is not supported" statement refers to native first-class integration, not the `auth.command` workaround. Configure, run the validation steps, ship.

The contingency proxy is a 2–3 hour safety net for a ~10–15% scenario, not a planned deliverable. Do not re-enable API keys. Do not fork Codex — `auth.command` is the maintainers' sanctioned extension point and upgrading later forfeits it.

---

## 8. Critical files / paths

- `~/.codex/config.toml` — Phase 0 (or contingency) Codex configuration. User-owned.
- `~/Desktop/Projects/codex-azure-bridge/` — only if MC is needed; does not exist yet.
- No pre-existing codebase to modify; `~/Desktop/Projects` is not a git repo.

## 9. Sources

Primary (documentation):
- OpenAI Codex config reference — https://developers.openai.com/codex/config-reference
- OpenAI Codex advanced config (auth.command) — https://developers.openai.com/codex/config-advanced
- Microsoft Codex + Azure OpenAI guide — https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/codex
- Azure OpenAI Entra ID / managed identity — https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/managed-identity
- Azure OpenAI RBAC roles — https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/role-based-access-control
- Azure OpenAI v1 API lifecycle — https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle
- Azure OpenAI Responses API — https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses
- Disable local auth — https://learn.microsoft.com/en-us/azure/ai-services/disable-local-auth
- Foundry Models availability matrix — https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure

Primary (source code, subject to change across Codex versions):
- `codex-rs/model-provider/src/bearer_auth_provider.rs` — bearer header injection
- `codex-rs/model-provider-info/src/lib.rs` — built-in provider list
- `codex-rs/config/src/host_name.rs` / `cloud_requirements.rs` — no URL validation
- `codex-rs/codex-api/src/endpoint/responses.rs` / `sse/responses.rs` — SSE handling
- `codex-rs/core/src/client.rs` / `codex-api/src/requests/headers.rs` — outbound headers

Issues:
- Codex #9083 (closed, not planned) — https://github.com/openai/codex/issues/9083
- Codex #15189 (closed via PR #16288, dynamic token refresh) — https://github.com/openai/codex/issues/15189
- Codex #4278 (closed, Azure bearer / custom DNS) — https://github.com/openai/codex/issues/4278
- Codex #8732 (open, DefaultAzureCredential request) — https://github.com/openai/codex/issues/8732
