KAIVOR NEWS — FP043 SUPABASE READING STORAGE
=============================================

WHAT THIS BUNDLE DOES
- Adds a PostgreSQL repository matching the existing Reading repository API.
- Uses the existing Supabase KaivorDatabase project when configured.
- Keeps SQLite as the local development and test backend.
- Adds an additive SQL migration for the five Reading tables.
- Enables Row Level Security without exposing database credentials to browsers.
- Declares the required Render environment variables without embedding secrets.
- Does not implement BorrowBox synchronisation; that remains pending authorised
  integration confirmation from Bolinda.

IMPORTANT
This bundle does not itself create tables in Supabase or deploy to Render.
You must run the supplied SQL migration and configure Render environment
variables before the hosted app can use Supabase.

INSTALLATION / DEPLOYMENT ORDER

1. Extract this bundle into the Kaivor project root, preserving folder paths.
2. Install dependencies:
   python -m pip install -r requirements.txt
3. Run local checks:
   python -m compileall -q reading reading_web.py
   python -m pytest -q tests/test_reading_foundation_fp041.py tests/test_reading_web_fp042.py tests/test_reading_postgres_fp043.py
4. In Supabase > KaivorDatabase > SQL Editor, run the complete file:
   migrations/reading/001_reading_schema.sql
5. Confirm these five tables exist under public:
   reading_books
   reading_notes
   reading_progress
   reading_lists
   reading_list_items
6. In Supabase > Project Settings / Connect, select Transaction pooler and
   copy its PostgreSQL URI (port 6543). Ensure it uses TLS / sslmode=require.
7. In Render > kaivor-news > Environment, configure:
   KAIVOR_READING_DATABASE_URL = full transaction-pooler URI
   KAIVOR_READING_PIN = unique passphrase, at least 8 characters
   KAIVOR_SESSION_SECRET = stable random value, at least 32 characters
   KAIVOR_COOKIE_SECURE = true
   KAIVOR_READING_REQUIRE_POSTGRES = true (declared in render.yaml)
   Generate the session secret locally with:
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   Never paste credentials into chat or commit them.
8. Deploy the code to Render only after the tests pass and the SQL migration
   is complete. Render's build installs psycopg from requirements.txt.
9. Test /reading, unlock it, add a disposable book, reload the page, confirm
   the book persists, then delete the disposable book.

LOCAL DEVELOPMENT
If KAIVOR_READING_DATABASE_URL is not set, the existing SQLite backend remains
active. Existing local tests continue to use temporary SQLite databases.

DATA SAFETY
- The SQL migration is additive; it does not drop or modify other tables.
- Existing SQLite data is not automatically migrated to Supabase.
- Keep any existing data/reading.db file until a separate data import is
  completed and verified.
- The PostgreSQL connection URI is a secret. Never expose it in browser code,
  Git, screenshots, or chat.
- No Supabase anon key or service-role API key is required by this adapter.
- Supabase RLS is enabled; no public REST access policies are created.

FILES
NEW:
- reading/postgres_repository.py
- migrations/reading/001_reading_schema.sql
- tests/test_reading_postgres_fp043.py
- docs/reading/READING_SUPABASE_FP043.md
- README_INSTALL_FP043_SUPABASE.txt
- CHANGELOG_FP043_SUPABASE.txt

REPLACEMENTS:
- reading_web.py
- requirements.txt
- render.yaml

ROLLBACK
Remove KAIVOR_READING_DATABASE_URL from Render to revert to SQLite mode.
Do not delete the Supabase tables or local SQLite file as part of rollback.
