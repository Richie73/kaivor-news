# Kaivor Improvement Engine — FP035

FP035 improves audit finding accuracy without changing project files or exposing matched secret values.

## Changes

- **Secret triage:** findings now include `confidence` and `triage_status` metadata. Token-like patterns in test/fixture paths are downgraded to low severity and marked `likely_test_fixture`; this is a heuristic, not proof that a value is safe.
- **Credential priority:** credential-shaped values outside test/fixture paths remain high-priority and are marked `review_required`. The report never stores the matched value.
- **URL false positives:** token-shaped text inside ordinary article URLs is ignored unless it follows a credential-like URL parameter. This avoids treating ordinary article slugs as API keys.
- **Artifact signature accuracy:** the `less` help-text detector now requires the help heading at the beginning of a `.py` file, preventing the detector's own code and regression tests from being misclassified.
- **Compatibility:** FP033 report fields, FP034 scope, command-line usage, report filenames, and read-only audit behavior remain supported.

## Important security note

A finding is a heuristic. Review high-priority credential findings securely on the device that holds the project. Do not paste actual credentials into chat or reports. If a value is confirmed live and exposed, revoke/rotate it through its provider. FP035 does not modify or delete flagged files.

## Run

```bash
python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py tests/test_kaimprove_fp035.py
python scripts/kaimprove.py audit --run-checks
```

The full project test suite requires all project dependencies from the project's dependency files to be installed.
