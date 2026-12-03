FROM python:3.11-slim

# No compiler needed: every dependency in requirements.txt ships manylinux wheels
# (amd64 and arm64), so build-essential is not installed.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app

# Dependencies first so code changes reuse this layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Backend code, migrations and the synthetic datasets.
COPY backend ./backend
COPY data ./data
# Committed benchmark results, served read-only by GET /api/benchmark/tradeoff.
COPY results/tradeoff.json ./results/tradeoff.json

# Run as an unprivileged user. It owns /app so the default SQLite file (/app/ibps.db,
# used when DATABASE_URL is unset) can be created.
RUN useradd --create-home --uid 10001 --user-group ibps \
    && chown -R ibps:ibps /app
USER ibps

EXPOSE 8000

# Healthy once the API answers GET /api/health. Startup solves the demo plans first,
# so allow a generous start period.
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)"

# Start Uvicorn; --app-dir puts backend/ on the import path.
CMD ["sh", "-c", "exec uvicorn --app-dir backend app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
