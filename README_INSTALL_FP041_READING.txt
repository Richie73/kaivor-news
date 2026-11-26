KAIVOR FP041 — READING FOUNDATION
=================================

WHAT THIS ADDS
- Local reading library for books and other reading formats.
- Reading status, notes, progress tracking, search and reading lists.
- Separate SQLite database at data/reading.db.
- No BorrowBox credentials or unsupported endpoints are used.

INSTALLATION (TERMUX)
1. Extract this ZIP into your Kaivor project folder, preserving its folder structure.
2. Copy/merge the included files into the matching paths in ~/Kaivor.
3. Allow overwriting kaivor.py when prompted. No existing database is overwritten.
4. From ~/Kaivor run:

   python -m compileall -q reading commands/reading.py kaivor.py
   python -m pytest -q tests/test_reading_foundation_fp041.py

5. Try:

   python kaivor.py reading add "Dune" --author "Frank Herbert" --format ebook
   python kaivor.py reading list

DATABASE
The module creates data/reading.db automatically on first use. Existing Kaivor data is not migrated or altered.

TESTING
Run the focused FP041 test suite with:
   python -m pytest -q tests/test_reading_foundation_fp041.py

Run the wider existing suite with:
   python -m pytest -q tests

ROLLBACK
Remove the new reading/ directory, commands/reading.py, tests/test_reading_foundation_fp041.py,
docs/reading/READING_FOUNDATION_FP041.md, and remove the reading import and command mapping
from kaivor.py. Keep data/reading.db if you want to preserve records for a later reinstall.
