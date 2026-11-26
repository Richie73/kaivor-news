# FP038 — Legacy Credential Retirement

## Changes
- Provider credentials now resolve from environment variables first, then `~/.config/kaivor/news_secrets.json`.
- `config/secrets.py` no longer reads `config/news_secrets.json` and no longer reports `legacy` as a credential source.
- `news_store.py` no longer reads project-local credential JSON.
- Regression tests assert that project-local legacy files are ignored.

## Safety
- This milestone does not delete, overwrite, or move the existing project-local credential file or its backup.
- Keep the legacy file outside version control until live provider verification is complete, then securely remove it in a separate cleanup step.
- Credential values must never be printed or included in reports or snapshots.

## Validation
Run:
```bash
python -m pytest -q tests/test_credential_migration_fp037.py tests/test_private_secrets_fp036.py
python -m pytest -q tests
python -m py_compile config/secrets.py news_store.py main.py
bash ~/Kaivor/scripts/kaivor_snapshot.sh
```
