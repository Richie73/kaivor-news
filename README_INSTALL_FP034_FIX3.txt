FP034 Compatibility Fix 3

Install from the project root (~/Kaivor) by extracting this ZIP into ~/Kaivor,
overwriting scripts/kaimprove.py and tests/test_kaimprove_fp034.py.

Run targeted tests:
python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py

Run the full suite:
python -m pytest -q tests

Run the scoped audit:
python scripts/kaimprove.py audit --run-checks

This fix restores the legacy summary.python_files report field. It does not modify
application code, repair her_access.py, stage files, commit, push, or deploy.
