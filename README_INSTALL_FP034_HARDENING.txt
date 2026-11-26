FP034 Artifact Detection Hardening

Install from the project root (~/Kaivor) by extracting this ZIP into ~/Kaivor.
The bundle replaces scripts/kaimprove.py and tests/test_kaimprove_fp034.py, and updates
 docs/KAIMPROVE_FP034.md. It does not touch application files or delete artifacts.

Targeted tests:
python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py

Full tests:
python -m pytest -q tests

Audit:
python scripts/kaimprove.py audit --run-checks

The engine identifies `less` pager help text accidentally saved as .py, reports it as CODE003,
and excludes it from syntax/compile checks without modifying or deleting the file.
No commit, push, or deployment is performed.
