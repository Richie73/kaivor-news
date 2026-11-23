FP130 — Huge stock library, no repeated photos — install notes

Files (9): stock_images.py, main.py, templates/index.html,
tests/test_stock_images_fp089.py,
tests/test_puzzle_no_stock_photo_fp128.py,
tests/test_stock_library_fp130.py, CHANGELOG_FP130.txt,
README_INSTALL_FP130.txt, BUNDLE_MANIFEST_FP130.txt.

No new env vars. No migration. No new dependencies (hashlib is
stdlib).

Install: copy the 9 files into ~/Kaivor (back up stock_images.py,
main.py and templates/index.html first), then run:

  cd ~/Kaivor
  python -m pytest tests/test_stock_images_fp089.py tests/test_puzzle_no_stock_photo_fp128.py tests/test_stock_library_fp130.py -q
  python -m pytest -q

Expected: targeted 57 passed; full 1132 passed / 0 failed /
2 skipped.

Push (one commit, exactly these 9 files):

  git add stock_images.py main.py templates/index.html tests/test_stock_images_fp089.py tests/test_puzzle_no_stock_photo_fp128.py tests/test_stock_library_fp130.py CHANGELOG_FP130.txt README_INSTALL_FP130.txt BUNDLE_MANIFEST_FP130.txt
  git commit -m "FP130: huge stock library, no repeated photos"
  git push origin main

Live check: /api/stock_image?q=<an AI headline>&category=Technology
returns a photo; the same headline with &attempt=1 returns a
different one; the served page contains shownStockUrls and
STOCK_PHOTO_MAX_ATTEMPTS. Phone check: scroll the Technology
feed — AI stories should each show a different photo.
