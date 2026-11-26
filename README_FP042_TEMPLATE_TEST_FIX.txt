KAIVOR FP042 — TEMPLATE PATH TEST FIX
====================================

WHY
The FP042 web test creates a Flask application from a module under tests/.
Flask's default relative template lookup therefore searches tests/templates,
not the project's templates/ directory. The production app's template path is
not changed.

WHAT
Replaces tests/test_reading_web_fp042.py with a version that explicitly points
the test Flask app at the project's root templates/ directory.

INSTALL (Termux)
1. Copy this ZIP to ~/storage/downloads/
2. Run:
   cd ~/Kaivor
   unzip -o ~/storage/downloads/Kaivor_FP042_Template_Test_Fix.zip -d ~/Kaivor

TEST
   cd ~/Kaivor
   python -m pytest -q tests/test_reading_foundation_fp041.py tests/test_reading_fp041.py tests/test_reading_web_fp042.py

EXPECTED
The previous TemplateNotFound: reading.html failure should be resolved.
This environment did not have Flask installed, so the corrected test could not
be executed here. Your Termux environment has Flask and should be used for
verification.

No production application code or database files are changed.
