FP036 — Private Credential Store
================================

Purpose
- Save API keys outside ~/Kaivor, in ~/.config/kaivor/news_secrets.json.
- Set the private directory to mode 700 and secrets file to mode 600 where supported.
- Lookup priority: environment variable > private store > legacy project config.
- Keep config/news_secrets.json as a read-only migration fallback; FP036 does not
  delete it or modify any credential values.
- Add a one-command snapshot script that creates a fresh archive and verifies that
  secrets files and environment files are excluded.

Install in Termux
1. Download this ZIP to Android Downloads.
2. Run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP036-Private-Credential-Store.zip -d ~/Kaivor

Test:
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_private_secrets_fp036.py
   python -m pytest -q tests
   python -m py_compile news_store.py config/secrets.py main.py

Create a safe snapshot:
   bash ~/Kaivor/scripts/kaivor_snapshot.sh

The snapshot is saved at:
   ~/storage/shared/Kaivor Snapshots/Kaivor-latest.zip
Android file manager:
   Pixel 6a/Kaivor Snapshots/Kaivor-latest.zip

Important migration notes
- This bundle never includes credentials and never prints credential values.
- When the app's /api/set_key endpoint is used, new values are saved to the private
  user store. Environment variables still take precedence.
- Existing config/news_secrets.json is retained as a fallback so the app does not
  abruptly lose configuration. After confirming the replacement keys work, remove
  old entries locally using a trusted local editor; do not paste keys into chat.
- Do not upload a ZIP if the snapshot script's validation fails.
