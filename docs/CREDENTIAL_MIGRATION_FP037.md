# FP037 — Credential Migration Verification

## Contract
Provider keys resolve in this order:
1. Non-empty environment variable.
2. `~/.config/kaivor/news_secrets.json`.
3. Legacy `config/news_secrets.json` (migration fallback only).

`get_provider_key(provider)` returns a key to application code.
`credential_source(provider)` returns only a source label and never includes the key.

Supported providers: OpenRouter, OpenAI, Guardian, Brave, NewsData, DeepSeek,
Anthropic, and Google.

## Scope and limits
This milestone does not validate keys with provider APIs, rotate credentials,
migrate files, or delete the legacy file. Confirm application functionality
before removing legacy entries. Keep credentials out of snapshots and logs.
