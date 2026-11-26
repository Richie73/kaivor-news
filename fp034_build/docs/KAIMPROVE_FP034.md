# Kaivor Improvement Engine — FP034

## Purpose
FP034 makes the audit engine aware of the repository's mixed layout. The default audit scope is the active root project. Nested independent projects and historical/generated directories are excluded from normal audit and build checks; no files are removed or moved.

## Commands

```bash
python scripts/kaimprove.py audit
python scripts/kaimprove.py audit --run-checks
python scripts/kaimprove.py audit --include-history
```

`--include-history` widens the audit scan only. It does not widen test collection or Python compilation.

## Quality gates

1. **Root test suite** — runs `python -m pytest -q tests` when root `tests/` exists.
2. **Python compilation** — compiles eligible `.py` files within the active scope. Dash-prefixed or otherwise suspicious Python filenames are excluded from compilation and reported as `CODE003` during audit.

Each check records its name, scope, command, result, exit code, duration, and output. Reports are written to `reports/kaimprove/kaimprove-report.json` and `reports/kaimprove/kaimprove-report.md`.

## Safety limits

- Read-only with respect to application source; it only writes its audit reports and normal Python/test cache artifacts.
- Does not automatically repair source, stage Git files, commit, push, or deploy.
- Credential-like values are never copied into findings; only the variable/pattern and file path are reported.
- Historical scanning is opt-in because archived code can contain stale errors and unrelated credentials.
