FP037.1 INSTALLATION — NEWSData PRIVATE STORE FIX

1. Extract this ZIP into ~/Kaivor, allowing main.py to be replaced.
2. Run:
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_newsdata.py tests/test_newsdata_fp0371.py tests/test_credential_migration_fp037.py
   python -m pytest -q tests
   python -m py_compile main.py config/secrets.py news_store.py
3. Confirm source without printing credentials:
   python - <<'PY'
from config import secrets
print("NewsData source:", secrets.credential_source("newsdata"))
PY

Expected source is "private" once a NewsData key is present in ~/.config/kaivor/news_secrets.json (or "environment" if the environment variable is set). If it is "missing", add a valid NewsData key locally; do not paste it into chat.

This bundle does not migrate or delete credentials. Keep the legacy file until verification is complete.
