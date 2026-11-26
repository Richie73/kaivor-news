# Kaivor Improvement Engine — FP033 Foundation

## Objective

Create a repeatable, local-first audit that produces a ranked backlog in both JSON
and Markdown. The engine is designed to become the safe front end for later
implementation, validation, packaging, and release automation.

## Commands

```bash
python scripts/kaimprove.py audit
python scripts/kaimprove.py audit --root . --output reports/kaimprove
python scripts/kaimprove.py audit --run-checks
```

The JSON report has a versioned schema and includes project inventory, heuristic
findings, severity, confidence, estimated effort, recommendations, and next-action IDs.

## Current checks

- Git repository metadata and working-tree status availability
- Python source syntax parsing
- Empty Python files
- Presence of test files, dependency manifests, and README documentation
- Heuristic credential-like patterns without including matched values in output
- Optional pytest and Python compilation commands

## Explicit non-goals for FP033

- No automatic code modification
- No package installation or network requests
- No git add/commit/push
- No production deployment or rollback
- No claim that static heuristics prove security, correctness, or factual accuracy

## Safety and future stages

The audit is intentionally read-only except for writing its two report files; when
`--run-checks` is enabled, Python may create `__pycache__` and the test suite may
write its normal temporary artifacts. Findings are advisory and must be verified.

Future stages should add a reviewed issue schema, dependency-aware plans, isolated
Git worktrees, generated patch validation, secret scanning with trusted tooling,
quality gates, and explicit deployment policy. Automated implementation should
not be enabled until the audit and validation stages demonstrate reliable results.
