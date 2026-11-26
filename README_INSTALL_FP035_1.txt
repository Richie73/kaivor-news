FP035.1 — LESS ARTIFACT DETECTION HOTFIX

INSTALL (Termux)
1. Download FP035.1-Less-Artifact-Detection-Hotfix.zip to Android Downloads.
2. Run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP035.1-Less-Artifact-Detection-Hotfix.zip -d ~/Kaivor

TARGETED TESTS
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py tests/test_kaimprove_fp035.py

FULL TESTS
   python -m pytest -q tests

AUDIT
   python scripts/kaimprove.py audit --run-checks

EXPECTED
- Targeted regression set: 18 passed.
- The Python compilation check should exclude her_access.py as a detected terminal-help artifact.
- The audit does not edit or delete her_access.py.

If the full test suite fails due to missing dependencies, install the project's requirements as appropriate and rerun; report the exact output before proceeding.
