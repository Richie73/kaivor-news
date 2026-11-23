FP131 — Stock photos must actually match the story
================================================
Install: copy the 6 files into ~/Kaivor (stock_images.py,
tests/test_stock_library_fp130.py,
tests/test_stock_relevance_fp131.py, CHANGELOG_FP131.txt,
README_INSTALL_FP131.txt, BUNDLE_MANIFEST_FP131.txt), keeping
a backup of stock_images.py first.

Expected test results:
- Targeted (FP089 + FP128 + FP130 + FP131): 64 passed.
- Full suite on the phone: 1139 passed, 0 failed, 2 skipped.

No new environment variables. No database changes.
