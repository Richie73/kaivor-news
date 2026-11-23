README_INSTALL_FP129.txt — Full-text reader
==========================================

No database step. No new env var.

Install: copy these files over the matching files in ~/Kaivor,
then run the targeted tests:

  cd ~/Kaivor
  python -m pytest tests/test_full_text_reader_fp129.py -q

Expected: 10 passed. Full suite: 1121 passed / 0 failed /
2 skipped.

Verify after deploy: open a Verge card, tap "Read full text"
— the full article appears in the drawer. Try it locked too:
it should ask you to unlock via Reading, like the AI Brief.
