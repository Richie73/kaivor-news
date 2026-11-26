FP034 COMPATIBILITY FIX — INSTALLATION

From Termux, copy this ZIP to Android's Download folder, then run:

cd ~/Kaivor || exit 1
unzip -o ~/storage/shared/Download/FP034-Compatibility-Fix-v2.zip -d ~/Kaivor

The ZIP contains project-relative paths. It replaces scripts/kaimprove.py and the FP034 test/docs files only.

Run targeted regression tests:
python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py

Run the complete root test suite:
python -m pytest -q tests

Run the scoped audit and quality checks:
python scripts/kaimprove.py audit --run-checks

No source application code is automatically modified, and this bundle does not stage, commit, push, or deploy changes.
