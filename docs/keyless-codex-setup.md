# Codex CLI against Azure OpenAI — new-machine setup

Takes a fresh developer machine to a working `codex` command that talks to Azure OpenAI / Azure AI Foundry via Microsoft Entra ID — **no API key, no local proxy**. This is the Phase 0 path from [`PLAN.md`](./PLAN.md); it was validated end-to-end on 2026-04-23 (see [`RESEARCH-NOTES.md`](./RESEARCH-NOTES.md) §live-check).

The whole thing is copy-paste for a competent developer; every step includes the command and the expected shape of the result.

---

## First, about that `codex login` prompt

When you first run `codex` on a fresh machine, or if you run `codex login`, you'll be asked to sign in three ways:

1. **Sign in with ChatGPT** (web browser)
2. **Sign in from another device** (device-code flow)
3. **Use an API key**

**You do not need any of these.** They authenticate the default built-in `openai` provider — i.e. if you want Codex to talk to OpenAI's hosted backend. You don't. You want it to talk to Azure via a custom provider whose `[auth]` block runs `az account get-access-token` for every request.

Specifically: **once you write the config in step 6 below and run `codex` with the Azure provider selected, the login prompt never appears.** The credential is resolved per-request by `auth.command`, entirely independent of `~/.codex/auth.json`. This was confirmed empirically — deleting `auth.json` and running `codex exec -p azure …` works cleanly.

Two configuration shapes (both covered in step 6):

- **Option A — top-level.** `model_provider = "azure_entra"` is the machine's default, so plain `codex` uses Azure. No login prompt, ever.
- **Option B — profile.** You keep your existing top-level provider (which might still prompt for OpenAI login) and use `codex -p azure …` to talk to Azure. Only `codex -p azure …` is guaranteed prompt-free; other `codex` commands still honor whatever the top-level provider expects.

**Do not run `codex login` as part of this setup.** If you already did and signed in to ChatGPT / with an API key, that's harmless — the Azure provider ignores it. `codex login status` will show your prior state; it doesn't affect the Azure path.

---

## Prerequisites

Three things the developer needs before starting:

1. macOS, Linux, or WSL2 shell.
2. An Azure account with access to the target Azure OpenAI / Foundry resource.
3. Either (a) the `Cognitive Services OpenAI User` role on the target resource, **or** (b) an admin who can grant it. Subscription-level `Contributor` alone does **not** include the required data action `Microsoft.CognitiveServices/accounts/OpenAI/responses/write`.

Skip ahead to [§Troubleshooting](#troubleshooting) for every specific error string we hit during validation — it's keyed on the error text.

---

## 1. Install the tools

```bash
# macOS (Homebrew)
brew install azure-cli node
npm install -g @openai/codex
```

Verify:

```bash
az --version | head -1     # expect >= 2.60
codex --version            # expect >= 0.122.0
```

Older Codex builds may not support `[model_providers.<id>.auth]` (command-backed bearer tokens); upgrade if yours predates that.

---

## 2. Sign in to Azure

In enterprise tenants with conditional-access policies, a bare `az login` can produce a token that Cognitive Services rejects. Use the explicit management scope:

```bash
az login --scope https://management.core.windows.net//.default
```

Confirm and pick the correct subscription if you have several:

```bash
az account show --query "{sub:name, user:user.name}" -o table
az account set --subscription "YOUR_SUB_NAME"   # optional
```

---

## 3. Identify the target resource and deployment

List the Azure OpenAI / Foundry resources you can see:

```bash
az cognitiveservices account list \
  --query "[?kind=='OpenAI' || kind=='AIServices'].{name:name, rg:resourceGroup, kind:kind, endpoint:properties.endpoint}" \
  -o table
```

Note that there are **two valid endpoint shapes**:

| Kind         | Endpoint                                          |
|--------------|---------------------------------------------------|
| `OpenAI`     | `https://<name>.openai.azure.com/`                |
| `AIServices` | `https://<name>.cognitiveservices.azure.com/`     |

Both accept the same Entra bearer tokens at `/openai/v1/responses`.

List deployments on the chosen resource:

```bash
az cognitiveservices account deployment list \
  --name <RESOURCE> --resource-group <RG> \
  --query "[].{deployment:name, model:properties.model.name, version:properties.model.version}" \
  -o table
```

Record two values:

- `ENDPOINT` — the host (`<name>.openai.azure.com` or `<name>.cognitiveservices.azure.com`)
- `DEPLOYMENT_NAME` — the **deployment** column, **not** the model column. Codex's `model =` field routes by deployment name.

---

## 4. Verify the data-plane role

```bash
UPN=$(az account show --query user.name -o tsv)
SUB=$(az account show --query id -o tsv)

az role assignment list --assignee "$UPN" --all --include-groups \
  --query "[?contains(scope, '<RESOURCE>')].{role:roleDefinitionName, scope:scope}" \
  -o table
```

You need one of these listed against the target resource (or its RG / subscription):

- `Cognitive Services OpenAI User` (preferred — minimum principle)
- `Cognitive Services User` (broader; also works — `dataActions = Microsoft.CognitiveServices/*`)
- `Cognitive Services OpenAI Contributor` (admin)

If none appear, ask an Owner / User Access Administrator of the resource to run:

```bash
az role assignment create \
  --assignee "$UPN" \
  --role "Cognitive Services OpenAI User" \
  --scope "/subscriptions/$SUB/resourceGroups/<RG>/providers/Microsoft.CognitiveServices/accounts/<RESOURCE>"
```

Propagation is usually instant, but can take a couple of minutes.

---

## 5. Sanity-check the wire before Codex

This one curl catches role, scope, endpoint, and deployment-name issues in one shot:

```bash
TOKEN=$(az account get-access-token \
  --resource https://cognitiveservices.azure.com \
  --query accessToken -o tsv)

curl -sS -w "\nHTTP %{http_code}\n" -X POST \
  "https://<ENDPOINT>/openai/v1/responses" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model":"<DEPLOYMENT_NAME>","input":"ping"}'
```

Expect: `HTTP 200` with JSON containing `"status": "completed"`. If not, jump to [§Troubleshooting](#troubleshooting) — do not continue until this works.

---

## 6. Configure Codex CLI

Edit `~/.codex/config.toml`. If the file already exists, use **Option B** (profile-based, non-destructive). If it's a fresh install, **Option A** is fine.

### Option A — top-level (fresh install)

```toml
model = "<DEPLOYMENT_NAME>"
model_provider = "azure_entra"
model_reasoning_effort = "medium"

[model_providers.azure_entra]
name = "Azure OpenAI (Entra)"
base_url = "https://<ENDPOINT>/openai/v1"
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

Run with a plain `codex …`.

### Option B — profile (existing Codex config)

Append these blocks; they don't conflict with any default or existing setup. Profiles are selected with `-p <name>`:

```toml
# ... your existing top-level config ...

[model_providers.azure_entra]
name = "Azure OpenAI (Entra)"
base_url = "https://<ENDPOINT>/openai/v1"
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

[profiles.azure]
model = "<DEPLOYMENT_NAME>"
model_provider = "azure_entra"
model_reasoning_effort = "medium"
```

Run with `codex -p azure …`. Your default `codex` command keeps using whatever it used before.

### Field notes

- `model` must be the **deployment name**, not a catalog name like `gpt-5-codex` — unless your deployment happens to share the catalog name.
- `model_reasoning_effort` must be **at least `medium`** when using Codex ≥ 0.122, which auto-injects `image_gen` and `web_search` tools. Azure rejects those combined with `minimal`.
- `refresh_interval_ms = 1800000` (30 min). Entra tokens last 60–90 min; 30 min keeps a 30–60 min safety margin while invoking `az` only twice an hour.
- `model_provider = "azure_entra"` is a label of your choosing. Codex has no built-in `azure` provider, so any identifier works.

---

## 7. First run

```bash
# Option A
codex exec --skip-git-repo-check "say hi in exactly three words"

# Option B
codex exec -p azure --skip-git-repo-check "say hi in exactly three words"
```

Expected: three words stream to the terminal; exit code 0. You're done.

To spot-verify auth on the wire, enable Codex's own telemetry:

```bash
RUST_LOG=info codex exec -p azure --skip-git-repo-check "one word: ok" 2>&1 \
  | grep -E "auth\.|http.response.status" | head -5
```

You should see `auth.header_attached=true`, `auth.header_name="authorization"`, `auth.env_openai_api_key_present=false`, and `http.response.status_code=200`.

---

## Troubleshooting

Keyed on the exact error string you'll see.

| Symptom | Cause | Fix |
|---|---|---|
| `AADSTS70043: refresh token has expired or is invalid due to sign-in frequency checks by conditional access` | Your Entra tenant enforces sign-in-frequency re-auth | `az login --scope https://management.core.windows.net//.default` |
| `PermissionDenied ... lacks the required data action Microsoft.CognitiveServices/accounts/OpenAI/responses/write` | Missing data-plane role; `Contributor` alone doesn't include this | Step 4 — get `Cognitive Services OpenAI User` granted on the resource |
| `HTTP 404` with no body (from the curl probe) | `model =` value does not match a real deployment name | `az cognitiveservices account deployment list` and use the `deployment` column, not the `model` column |
| Error from Codex: `The following tools cannot be used with reasoning.effort 'minimal': image_gen, web_search.` | Codex auto-injects those tools; Azure disallows them with `minimal` | Set `model_reasoning_effort = "medium"` or higher |
| Codex ignores the `[auth]` block — still asks for an API key | Codex CLI predates PR #16288 (`auth.command` support) | `npm install -g @openai/codex@latest` |
| `HTTP 401` after ~30+ min idle | Token cache too loose for this tenant | Keep `refresh_interval_ms` ≤ 1 800 000 |
| Bearer is clearly valid but Azure returns 401 for a Foundry resource | Some newer Foundry endpoints want the `ai.azure.com` audience | Change `--resource` to `https://ai.azure.com` in the `args` list |
| `HTTP 400` citing an `x-codex-*` header | An APIM in front of Foundry is enforcing a header allowlist | Use the contingency bridge in this repo — see next section |
| `codex --version` shows `0.120` or earlier | Auth mechanism not present | Upgrade; re-run step 1 |
| Running `codex` prompts you to sign in with ChatGPT / device code / API key | You're using **Option B** (profile) and ran plain `codex` instead of `codex -p azure` | Use `codex -p azure …` for Azure; either dismiss the prompt or switch to Option A if you don't need OpenAI's default provider. See [§First, about that `codex login` prompt](#first-about-that-codex-login-prompt) |
| You clicked through `codex login` out of habit | Harmless | `auth.json` is only consulted by the default `openai` provider; Azure-via-`auth.command` ignores it entirely. No action needed. |

### If the `auth.command` path ever stops working

The local header-sanitizer proxy in this repo is unused in the Phase 0 path but remains as insurance. If a future Azure-side change rejects Codex's `x-codex-*` headers:

```bash
# In the CodexBridge repo, in a separate terminal:
pip install -e .
python -m codexbridge --upstream https://<ENDPOINT>
```

Then change your Codex `base_url` to `http://127.0.0.1:8787/openai/v1`. See [`examples/config.contingency.toml`](../examples/config.contingency.toml). The proxy strips `x-codex-*`, `x-stainless-*`, and any inbound auth headers, injects a fresh Entra bearer, and streams SSE verbatim. It binds `127.0.0.1` only.

---

## What this doesn't do

- Does not use OpenAI's hosted Codex backend — every request goes to your Azure resource.
- Does not disable `az login` requirements — you re-auth when the Azure CLI session expires (typically every 24h, or sooner under conditional access).
- Does not handle ChatGPT-account-flavored Codex features that depend on OpenAI-hosted services (memories, shared sessions, etc.).
- Does not change Azure's model availability — you can only target deployments that exist on your resource.

## Background

- [`PLAN.md`](./PLAN.md) — research and architecture decisions
- [`RESEARCH-NOTES.md`](./RESEARCH-NOTES.md) — primary-source evidence (Codex source tree, MS Learn)
- [`../examples/config.phase0.toml`](../examples/config.phase0.toml) — minimal TOML example, copy-and-substitute
- [`../examples/config.contingency.toml`](../examples/config.contingency.toml) — contingency TOML when the bridge is in use
