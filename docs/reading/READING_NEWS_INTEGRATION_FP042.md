# Kaivor News Reading Integration — FP042

## Scope

FP042 connects the existing provider-independent `reading/` domain to the Flask-based Kaivor News application.

It adds:
- A dedicated mobile-first `/reading` page.
- A separate Reading PIN gate backed by signed Flask sessions.
- Private JSON endpoints for books, notes, progress, reading lists and provider status.
- A direct BorrowBox launcher.
- An explicit disabled-sync state until Bolinda confirms an authorised integration route.

## Security model

Kaivor News does not currently provide general user accounts. Reading data must therefore not be exposed through the public News interface without a separate access gate.

Configure both:
- `KAIVOR_READING_PIN`: private PIN/passphrase, at least 8 characters.
- `KAIVOR_SESSION_SECRET`: stable random signing secret. Generate with `python -c 'import secrets; print(secrets.token_urlsafe(48))'`.

On HTTPS hosting, also set `KAIVOR_COOKIE_SECURE=true`.

Do not reuse a banking PIN or paste these secrets into source control or chat. The PIN is never sent to BorrowBox and is not stored in the reading database.

If `KAIVOR_READING_PIN` is missing/shorter than 8 characters, or `KAIVOR_SESSION_SECRET` is missing/shorter than 32 characters, the UI remains locked and all Reading APIs return HTTP 503.

## Database and hosting

The default database is `data/reading.db`. Override with `KAIVOR_READING_DB_PATH`.

The current `render.yaml` does not declare a persistent disk. Render's ordinary service filesystem is not a safe long-term store for a personal library across rebuilds/deploys. Before relying on a hosted deployment as the authoritative library, attach a persistent disk (check current Render pricing first) and set, for example:

`KAIVOR_READING_DB_PATH=/var/data/reading.db`

Only use `/var/data` if a persistent disk is actually mounted there. Do not add a paid disk automatically as part of this milestone.

## BorrowBox boundary

The app opens the official BorrowBox website. It does not:
- collect or store BorrowBox credentials;
- automate login;
- scrape the BorrowBox website;
- call undocumented endpoints;
- claim loans, due dates, catalogue or progress synchronisation.

The adapter remains replaceable. Add real synchronisation only after Bolinda confirms a documented and authorised integration method.

## API surface

- `GET /api/reading/dashboard`
- `GET|POST /api/reading/books`
- `GET|PATCH|DELETE /api/reading/books/<id>`
- `GET|POST /api/reading/books/<id>/notes`
- `POST /api/reading/books/<id>/progress`
- `GET|POST /api/reading/lists`
- `GET|POST /api/reading/lists/<id>/books`
- `GET /api/reading/providers`

All API routes require an unlocked Reading session.

## Validation

Run:
```bash
python -m compileall -q main.py reading reading_web.py
python -m pytest -q tests/test_reading_foundation_fp041.py
python -m pytest -q tests/test_reading_web_fp042.py
```

The web tests require Flask, already declared in `requirements.txt`. The obsolete `test_reading_fp041.py` import/API mismatch was also replaced with tests for the current FP041 service.

## Rollback

Restore the previous `main.py` and `templates/index.html`, then remove:
- `reading_web.py`
- `templates/reading.html`
- `tests/test_reading_web_fp042.py`

The additive methods in `reading/repository.py` and `reading/service.py` can safely remain; they do not alter existing database tables. Keep `data/reading.db` to preserve reading records.
