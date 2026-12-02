# Kaivor News (Flask PWA) — Cloud Run image
#
# Mirrors the Render service exactly:
#   build: pip install -r requirements.txt -r requirements-postgres.txt
#   start: gunicorn main:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120
#   python: 3.12 (the app uses multi-line f-strings, PEP 701, which are
#   a SyntaxError under 3.11 — the Cloud Run image must be 3.12 even
#   though render.yaml still says PYTHON_VERSION 3.11.9)
#
# Build context is the kaivor-news repo root. Add this file (and
# .dockerignore) to the repo root, then build with:
#   gcloud builds submit --tag europe-west2-docker.pkg.dev/<PROJECT>/kaivor/kaivor-news:<SHA> .
#
# Notes:
# - Workers stay at 1: the news cache is in-process memory, so more
#   workers would split it (same as on Render).
# - The app writes local JSON state at runtime (config/news_sources.json,
#   data/*.json, ~/.config/kaivor/news_secrets.json). Cloud Run's
#   filesystem is writable but ephemeral: anything written is lost when
#   the container is replaced. See DEPLOY-PLAN.md "Local JSON data".
# - Runs as root, as on Render, so those runtime writes never hit a
#   permission error.
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt requirements-postgres.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-postgres.txt

COPY . .

# Cloud Run sets $PORT (default 8080). gunicorn must bind to it.
CMD ["sh", "-c", "exec gunicorn main:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120"]
