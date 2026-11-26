# FP041 — Reading Foundation

## Purpose

Adds a provider-independent reading domain to Kaivor. It works without BorrowBox credentials, network access, or an external API. BorrowBox is deliberately not reverse-engineered or accessed through undocumented endpoints.

## Architecture

- `reading/models.py`: immutable domain records and allowed status/format values.
- `reading/repository.py`: isolated SQLite persistence in `data/reading.db`.
- `reading/service.py`: application-level validation and use cases.
- `commands/reading.py`: command-line interface.
- `kaivor.py`: registers the `reading` command.

The module owns its database tables and does not modify Kaivor's existing memory, news, or knowledge schemas. The provider fields on book records are metadata slots for a future approved adapter; they do not imply a live BorrowBox connection.

## Included capabilities

- Add and list books, eBooks, audiobooks, magazines, newspapers, and print items.
- Track `want_to_read`, `reading`, `paused`, `finished`, and `abandoned` states.
- Search title, author, and description.
- Save personal notes with optional page/chapter references.
- Record progress in percent, pages, minutes, or chapters.
- Create reading lists and add books to them.
- Foreign-key constraints and cascading deletion for dependent notes/progress/list entries.

## CLI examples

```bash
python kaivor.py reading add "Dune" --author "Frank Herbert" --format ebook
python kaivor.py reading list
python kaivor.py reading status 1 reading
python kaivor.py reading note 1 "Interesting idea" --page "Chapter 3"
python kaivor.py reading progress 1 25 --unit percent
python kaivor.py reading search "Frank Herbert"
```

## Data and privacy

The default database is `data/reading.db`. It contains only data entered into this module. No library credentials, BorrowBox session tokens, or copyrighted book files are requested or stored. Back up this database with the rest of Kaivor's user data.

## Verification

```bash
python -m compileall -q reading commands/reading.py kaivor.py
python -m pytest -q tests/test_reading_foundation_fp041.py
```

## Known limitations / next milestones

- No BorrowBox API or synchronization is implemented. Await written confirmation from Bolinda about supported integration methods.
- AI-powered reading assistance and knowledge extraction are intentionally deferred until the data model and approved source-material boundaries are agreed.
- The first release is a functional local foundation, not yet a graphical reading dashboard.
