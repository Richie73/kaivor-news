KAIVOR FP035 — INSTALLATION
===========================

Bundle contents
---------------
scripts/kaimprove.py          Complete replacement (FP035.0)
tests/test_kaimprove_fp035.py New regression tests
docs/KAIMPROVE_FP035.md       Milestone notes
CHANGELOG_FP035.txt           Change summary

Install in Termux
-----------------
1. Download FP035-Security-Triage-Accuracy.zip to Android Downloads.
2. In Termux run:

   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP035-Security-Triage-Accuracy.zip -d ~/Kaivor

   If the ZIP is stored elsewhere, change only the ZIP path above.

3. Run targeted regression tests:

   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py tests/test_kaimprove_fp035.py

4. Run the project audit and scoped checks:

   python scripts/kaimprove.py audit --run-checks

5. Optional: run the complete test suite after confirming project dependencies are installed:

   python -m pytest -q tests

Notes
-----
- This bundle replaces only scripts/kaimprove.py and adds the FP035 test and docs files.
- Existing files are overwritten only at the matching paths listed above; unrelated files are untouched.
- The audit is read-only with respect to source files. It writes its normal reports under reports/kaimprove/.
- Test/fixture path detection is heuristic. A low-priority test finding is not proof a value is harmless.
- Do not share actual credentials in reports or chat. Rotate confirmed exposed credentials through the relevant provider.
- No Git commit, push, deployment, or cleanup is performed by this bundle.
