FP038 — Legacy Credential Retirement

INSTALL
1. Copy this ZIP to Android Downloads.
2. In Termux run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP038-Legacy-Credential-Retirement.zip -d ~/Kaivor

VALIDATE
   python -m pytest -q tests/test_credential_migration_fp037.py tests/test_private_secrets_fp036.py
   python -m pytest -q tests
   python -m py_compile config/secrets.py news_store.py main.py

SNAPSHOT
   bash ~/Kaivor/scripts/kaivor_snapshot.sh

IMPORTANT
This bundle stops reading the legacy project-local credential file; it does not delete that file or its backup. The private store and environment variables remain supported. Do not share credential values or paste secrets files into chat.
