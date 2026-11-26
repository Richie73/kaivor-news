# Kaivor Improvement Engine FP034

FP034 scopes routine audits and build checks to the active root project. Historical nested projects, backups, generated reports, caches, and suspicious dash-prefixed Python filenames are excluded from default compilation. Use `--include-history` to include archived code in audit scanning only; build checks remain scoped to root `tests/` and eligible active Python files.

The engine is read-only with respect to application source. It writes audit reports under `reports/kaimprove/`. The report schema keeps FP033-compatible fields (`schema_version`, `checks.files_modified_by_audit`, finding `id`, and `priority_rank`) while exposing FP034 fields (`engine_version`, `code`, `severity`, and named quality checks).

Commands:

```bash
python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py
python -m pytest -q tests
python scripts/kaimprove.py audit --run-checks
```

A failed syntax/compile check should be investigated before any repair. Do not automatically rewrite, stage, commit, push, or deploy project files.


## Non-source artifact detection

The audit recognizes terminal `less` help text saved as a `.py` file by inspecting content markers.
It reports the file as `CODE003`, excludes it from syntax and compilation checks, and never edits or
deletes the file. Other genuine Python syntax errors remain reported normally.
