KAIVOR NEWS — FP042 READING INTEGRATION
========================================

BUNDLE CONTENTS
- Private Reading section in Kaivor News.
- PIN-gated session access.
- Book library, status changes, search and format support.
- Progress records, personal notes and reading lists.
- BorrowBox official-site launcher and provider status.
- API and regression tests.
- No BorrowBox login automation or unsupported synchronisation.

IMPORTANT SECURITY SETUP
Kaivor News does not currently have general user accounts. The Reading section
is locked until you configure a separate access PIN.

Configure these environment variables in the hosting service (Render) or local
Termux environment:

1. KAIVOR_READING_PIN
   - At least 8 characters.
   - Use a unique passphrase; do not reuse a banking PIN.

2. KAIVOR_SESSION_SECRET
   Generate once with:
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   Save the generated value in the hosting environment. Keep it stable across
   restarts/deploys. Never put it in source code or upload it in the ZIP.

3. KAIVOR_COOKIE_SECURE=true
   Set this on HTTPS production hosting. For local plain-HTTP testing, leave
   it unset or false.

DATABASE / HOSTING WARNING
The database defaults to data/reading.db. The current Render configuration
does not attach a persistent disk. A normal Render filesystem may be reset
during redeploys/rebuilds. Before storing important reading records on Render,
check current disk pricing, attach a persistent disk, and set:
   KAIVOR_READING_DB_PATH=/var/data/reading.db
Use that path only if /var/data is actually the mounted persistent disk.
Do not assume the database is durable until this is configured.

INSTALLATION — TERMUX
1. Make sure the latest Kaivor project is backed up.
2. Copy Kaivor_FP042_Reading_News.zip to Termux Downloads or the project folder.
3. Extract the ZIP into the existing project root, preserving folders.

Commands (assuming the bundle is in ~/storage/downloads):
   cd ~/Kaivor
   unzip -o ~/storage/downloads/Kaivor_FP042_Reading_News.zip -d ~/Kaivor

4. Activate the same Python environment used to run Kaivor News, then install
   declared dependencies if needed:
   pip install -r requirements.txt

5. Compile:
   python -m compileall -q main.py reading reading_web.py

6. Run the existing Reading Foundation tests:
   python -m pytest -q tests/test_reading_foundation_fp041.py

7. Run the new web integration tests:
   python -m pytest -q tests/test_reading_web_fp042.py

8. Start locally:
   python run.py
   or use the existing Gunicorn command:
   gunicorn main:app --bind 0.0.0.0:5000 --workers 1 --threads 4 --timeout 120

OPEN THE FEATURE
Open Kaivor News and tap the new "Reading" link in the category strip.
Unlock using the configured KAIVOR_READING_PIN.

BORROWBOX STATUS
BorrowBox is not connected yet. The app opens the official BorrowBox site and
keeps synchronisation disabled pending Bolinda's written confirmation of an
authorised API or partner integration.

FILES
REPLACEMENTS:
- main.py
- templates/index.html
- reading/__init__.py
- reading/repository.py
- reading/service.py
- tests/test_reading_fp041.py

NEW:
- reading_web.py
- templates/reading.html
- tests/test_reading_web_fp042.py
- docs/reading/READING_NEWS_INTEGRATION_FP042.md
- README_INSTALL_FP042_READING_NEWS.txt
- CHANGELOG_FP042_READING_NEWS.txt

ROLLBACK
Restore your pre-install main.py and templates/index.html backups. Remove
reading_web.py, templates/reading.html and tests/test_reading_web_fp042.py.
Do not delete data/reading.db if you want to keep any books, notes or progress.
