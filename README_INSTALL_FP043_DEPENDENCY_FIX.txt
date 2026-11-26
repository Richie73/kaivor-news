FP043 DEPENDENCY FIX — TERMUX / RENDER

psycopg[binary] depends on psycopg-binary, which has no compatible wheel for
Android/Termux. The PostgreSQL driver is only needed on hosted Render.

1. Extract this ZIP into ~/Kaivor, preserving paths and overwriting files.
2. In Termux run:
   cd ~/Kaivor
   python -m pip install -r requirements.txt
3. Do NOT install requirements-postgres.txt in Termux.
4. Render's buildCommand installs both files, so Render gets psycopg[binary].

Then run:
   python -m compileall -q reading reading_web.py
   python -m pytest -q tests/test_reading_foundation_fp041.py tests/test_reading_web_fp042.py tests/test_reading_postgres_fp043.py

Do not deploy yet. Complete the SQL migration and Render environment
configuration before deployment.
