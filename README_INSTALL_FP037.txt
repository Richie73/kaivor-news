FP037 — Credential Migration Verification
=========================================

Purpose
- Provide one consistent provider-key loader for OpenRouter, Guardian, Brave,
  NewsData, DeepSeek, OpenAI, Anthropic, and Google.
- Use precedence: environment variable > private user store >
  legacy project-local config/news_secrets.json.
- Expose source metadata only (environment/private/legacy/missing), never key
  values, for safe migration diagnostics.
- Keep existing config/secrets.py constants compatible with current imports.
- Does not migrate, delete, print, or modify any real credential.

Install in Termux
1. Download FP037-Credential-Migration-Verification.zip to Downloads.
2. Run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP037-Credential-Migration-Verification.zip -d ~/Kaivor

Tests:
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_credential_migration_fp037.py
   python -m pytest -q tests
   python -m py_compile config/secrets.py main.py news_store.py

Expected targeted result: 6 passed.

Security notes
- No credentials are included in this bundle.
- Do not paste credentials into chat or include them in project ZIPs.
- The legacy file remains a read-only fallback until you verify all provider
  integrations and remove its old entries locally.
- This milestone does not prove that provider keys are valid; it tests local
  resolution precedence only.
- To create a clean project snapshot after testing, run:
   bash ~/Kaivor/scripts/kaivor_snapshot.sh
