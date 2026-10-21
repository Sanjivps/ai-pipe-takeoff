# syntax=docker/dockerfile:1
# Estimator — AI pipe takeoff. One image: FastAPI backend + the built web app on :8000.
#
#   docker build -t estimator .
#   docker run -p 127.0.0.1:8000:8000 -v estimator-data:/data --env-file backend/.env estimator
#
# The app has no sign-in until a user account exists: publish it beyond localhost only behind
# an HTTPS proxy with AUTH_REQUIRED=true and ALLOWED_HOSTS set (docs/DEPLOYMENT.md).
#
# Data (SQLite DB, uploaded PDFs, renders, LLM cache) lives in /data — mount a volume.

# ---------------------------------------------------------------- 1. web app build
FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------- 2. runtime
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    DATA_DIR=/data
WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements-postgres.txt ./
# Includes the optional PostgreSQL driver (DATABASE_URL=postgresql+psycopg://...).
RUN pip install -r requirements-postgres.txt
COPY backend/app ./app
COPY backend/scripts/backup.py ./scripts/backup.py
# OCR self-check: the bundled models load and read a test label (fails the build otherwise).
RUN python -m app.pipeline.ocr_text
COPY --from=frontend /app/frontend/dist /app/frontend/dist
RUN useradd --create-home --uid 10001 estimator \
    && mkdir -p /data && chown estimator:estimator /data
USER estimator
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
