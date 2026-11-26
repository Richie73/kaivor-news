KAIVOR READING FOUNDATION — MILESTONE RF001
===========================================

Purpose
-------
Adds a provider-independent SQLite reading domain to Kaivor. This milestone
provides book tracking, reading progress, personal notes, reading lists,
search, and summary counts. It uses only the Python standard library.

Important boundaries
--------------------
- No BorrowBox API, login, scraping, or automatic synchronization is included.
- No existing app entry point or news module is modified.
- This is an engine/service foundation, not yet a UI or AI summarizer.
- Database defaults to data/reading.sqlite3; choose a private data directory.
- Keep this module's data out of public repositories and backups that are shared.

Install in Termux
-----------------
1. Extract this ZIP in Downloads or another easy-to-find folder.
2. Copy the module into the existing project. From Termux, adjust the ZIP path
   if Android saved it elsewhere:

   cd ~/Kaivor
   unzip -o ~/storage/shared/Download/Kaivor-Reading-Foundation-RF001.zip \
     'modules/reading/*' 'tests/test_reading_service.py' -d .

   If your ZIP is stored elsewhere, replace the ZIP path above with its actual
   location. The archive contains paths relative to the project root.

3. Run tests from the project root:

   python -m unittest discover -s tests -p 'test_reading_service.py' -v
   python -m compileall -q modules/reading tests/test_reading_service.py

Quick smoke test
----------------
python - <<'PY'
from modules.reading import ReadingService
s = ReadingService('data/reading.sqlite3')
b = s.add_book('Example book', author='Example author')
s.add_note(b.id, 'My first reading note')
print(s.summary())
s.close()
PY

API overview
------------
from modules.reading import ReadingService

service = ReadingService('data/reading.sqlite3')
book = service.add_book('Title', author='Author', format='ebook')
service.set_progress(book.id, 25, unit='percent')
service.add_note(book.id, 'A useful idea', kind='idea', locator='Chapter 3')
reading_list = service.create_list('Read next')
service.add_to_list(reading_list.id, book.id)
print(service.list_books(status='to_read'))
print(service.summary())
service.close()

Supported book formats: ebook, audiobook, print, other, unknown
Supported statuses: to_read, reading, completed, paused, abandoned
Supported note kinds: note, idea, quote, question
Progress units: percent, pages, minutes, chapter (numeric value 0–100)

Changelog
---------
RF001: initial isolated reading domain, SQLite schema version 1, validation,
book CRUD/search, progress tracking, notes, lists, summary and unit tests.
