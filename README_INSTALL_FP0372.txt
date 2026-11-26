FP037.2 — NewsData Test Isolation Fix

Install
1. Download FP037.2-NewsData-Test-Isolation-Fix.zip to Android Downloads.
2. In Termux run:
   cd ~/Kaivor || exit 1
   unzip -o ~/storage/shared/Download/FP037.2-NewsData-Test-Isolation-Fix.zip -d ~/Kaivor

Targeted tests
   cd ~/Kaivor || exit 1
   python -m pytest -q tests/test_newsdata.py tests/test_newsdata_fp0371.py tests/test_newsdata_fp0372.py

Full suite
   python -m pytest -q tests

Compilation
   python -m py_compile main.py config/secrets.py news_store.py

Expected targeted result: 8 passed (including FP037.2 isolation regression).

This bundle changes tests and documentation only. It does not modify production credential loading, access credential values, or remove the legacy secrets file.
