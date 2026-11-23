FP132 — One word of evidence is never enough
==========================================
Install: copy the 7 files into ~/Kaivor (stock_images.py,
tests/test_stock_images_fp089.py,
tests/test_stock_relevance_fp131.py,
tests/test_stock_match_quality_fp132.py, CHANGELOG_FP132.txt,
README_INSTALL_FP132.txt, BUNDLE_MANIFEST_FP132.txt), keeping
a backup of stock_images.py first.

Expected test results:
- Targeted (FP089 + FP128 + FP130 + FP131 + FP132): 69 passed.
- Full suite on the phone: 1144 passed, 0 failed, 2 skipped.

No new environment variables. No database changes.
