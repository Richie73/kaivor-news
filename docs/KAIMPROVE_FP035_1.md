# FP035.1 — Less Artifact Detection Hotfix

## Problem
The FP035 detector stripped terminal overstrike formatting but required the `SEARCHING` section to appear inside the first 1,800 bytes. The real `her_access.py` pager-help artifact has that section later, so it was parsed as Python and failed compilation.

## Fix
- Detect the opening `SUMMARY OF LESS COMMANDS` signature after overstrike normalization.
- Require the characteristic `MOVING` and `COMMANDS MARKED WITH` help text within the opening sample.
- Do not require `SEARCHING` to be within the truncated sample.
- Keep the artifact untouched and excluded from Python syntax/compile checks.
- Add a regression test using representative overstrike text and a `SEARCHING` section beyond the sample window.
- No secrets, unrelated files, or project source artifacts are modified by the audit.

## Verification
Run the FP033–FP035 regression set, then the full root test suite and the read-only audit in Termux. The hotfix does not delete or rewrite `her_access.py`.
