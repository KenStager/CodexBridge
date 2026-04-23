# CodexBridge

Keyless Entra-ID auth for OpenAI Codex CLI against Azure OpenAI / Microsoft Foundry.

Status: planning. See `~/.claude/plans/rippling-dazzling-starfish.md` for the research findings and build plan.

## Goal

Let Codex CLI use Azure OpenAI in enterprise environments where API-key auth is disabled. The primary path uses Codex CLI's own `[model_providers.<id>.auth]` command-backed bearer token mechanism to shell out to `az account get-access-token` — no bridge required. A thin header-sanitizer proxy is the narrowly scoped contingency if Azure rejects Codex's `x-codex-*` request headers.
