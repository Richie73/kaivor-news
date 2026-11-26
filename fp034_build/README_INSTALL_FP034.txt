KAIVOR IMPROVEMENT ENGINE — FP034 INSTALL

Purpose
- Scope the default audit to the active root project.
- Exclude nested Kaivor projects, archives, backups, caches, and generated reports from normal checks.
- Run pytest only against root tests/.
- Compile only eligible active Python files; report suspicious filenames without parsing them.
- Show check scope, commands, exit codes, and failure details in the reports.

Install (Termux)
1. Copy FP034-Kaivor-Improvement-Engine.zip to:
   ~/storage/shared/Download/FP034-Kaivor-Improvement-Engine.zip
2. Run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP034-Kaivor-Improvement-Engine.zip -d ~/Kaivor

The ZIP contains scripts/kaimprove.py as a complete replacement and adds tests/test_kaimprove_fp034.py. It does not edit application files, stage/commit changes, push, or deploy.

Run targeted tests
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_kaimprove_fp033.py tests/test_kaimprove_fp034.py

Run the full root test suite
   python -m pytest -q tests

Run the scoped audit and checks
   python scripts/kaimprove.py audit --run-checks

Optional historical audit (audit scanning only; does not widen test/compile scope)
   python scripts/kaimprove.py audit --include-history

Reports are written to reports/kaimprove/kaimprove-report.json and reports/kaimprove/kaimprove-report.md. The engine creates/updates these report files when run. Review the report before making any fixes. No files are automatically repaired.

After testing, create the latest project snapshot
   cd ~/Kaivor || exit 1
   mkdir -p ~/storage/shared/Kaivor\ Snapshots
   zip -r -FS ~/storage/shared/Kaivor\ Snapshots/Kaivor-latest.zip . -x '.git/*' '*/.git/*' '*/__pycache__/*' '__pycache__/*' '.venv/*' '*/.venv/*' 'venv/*' '*/venv/*' '.pytest_cache/*' '*/.pytest_cache/*' 'reports/kaimprove/*' '*.pyc' '.env' '*/.env' '*.key' '*.pem'

Android location: Pixel 6a/Kaivor Snapshots/Kaivor-latest.zip
