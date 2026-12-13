# syntax=docker/dockerfile:1
# Estimator — AI pipe takeoff. One image: FastAPI backend + the built web app on :8000.
#
#   docker build -t estimator .
#   docker run -p 127.0.0.1:8000:8000 -v estimator-data:/data --env-file backend/.env estimator
#
# The app has no sign-in until a user account exists: publish it beyond localhost only behind
# an HTTPS proxy with AUTH_REQUIRED=true and ALLOWED_HOSTS set. For a server, use the
# production kit instead: docker-compose.prod.yml + deploy/README.md (Caddy with automatic
# HTTPS, nightly backups, health checks).
#
# Data (SQLite DB, uploaded PDFs, renders, LLM cache) lives in /data — mount a volume.

# ---------------------------------------------------------------- 1. web app build
FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------- 2. DWG converter
# estimator-dwg2dxf (tools/dwg2dxf: ACadSharp, MIT, on .NET, MIT): DWG uploads work out of the
# box. Built on the build machine's own platform for the image's platform (no emulation), as
# one self-contained file: the runtime image needs no .NET install.
FROM --platform=$BUILDPLATFORM mcr.microsoft.com/dotnet/sdk:10.0.405 AS dwg2dxf
ARG TARGETARCH
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
WORKDIR /src
COPY tools/dwg2dxf/Dwg2Dxf.csproj tools/dwg2dxf/packages.lock.json tools/dwg2dxf/nuget.config \
     tools/dwg2dxf/Program.cs tools/dwg2dxf/NOTICE.txt ./
# Packages exactly as locked (versions and hashes in packages.lock.json), from nuget.org only.
RUN --mount=type=cache,target=/root/.nuget/packages \
    rid="linux-$([ "$TARGETARCH" = arm64 ] && echo arm64 || echo x64)" \
    && dotnet publish -c Release -r "$rid" -p:RestoreLockedMode=true -o /out \
    && mkdir -p /out/doc \
    && cp NOTICE.txt /out/doc/NOTICE.txt \
    && cp /usr/share/dotnet/LICENSE.txt /out/doc/dotnet-LICENSE.txt \
    && cp /usr/share/dotnet/ThirdPartyNotices.txt /out/doc/dotnet-ThirdPartyNotices.txt

# ---------------------------------------------------------------- 3. runtime
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    DATA_DIR=/data
# Backups: pg_dump/psql for a PostgreSQL database (scripts/backup.py), rclone for the
# optional off-site copy (deploy/backup/backup-loop.sh) and age to encrypt the archives
# (BACKUP_AGE_RECIPIENTS). PostgreSQL licence, MIT and BSD-3-Clause. tzdata (public domain):
# export dates in DISPLAY_TIMEZONE (app/timefmt.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends age ca-certificates postgresql-client rclone tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements-postgres.txt backend/requirements-monitoring.txt ./
# Includes the optional PostgreSQL driver (DATABASE_URL=postgresql+psycopg://...) and the
# optional Sentry client (active only when SENTRY_DSN is set).
RUN pip install -r requirements-postgres.txt -r requirements-monitoring.txt
COPY --from=dwg2dxf /out/estimator-dwg2dxf /usr/local/bin/estimator-dwg2dxf
COPY --from=dwg2dxf /out/doc/ /usr/share/doc/estimator-dwg2dxf/
COPY backend/app ./app
# Database migrations: applied by the app at startup (app/db.py).
COPY backend/alembic.ini ./alembic.ini
COPY backend/alembic ./alembic
COPY backend/scripts/backup.py ./scripts/backup.py
COPY deploy/backup/backup-loop.sh /usr/local/bin/estimator-backup-loop
# OCR self-check: the bundled models load and read a test label (fails the build otherwise).
RUN python -m app.pipeline.ocr_text
# DWG self-check: a small drawing goes DXF -> DWG 2018 -> DXF through the converter.
RUN python -m app.pipeline.dwg_convert --self-check
COPY --from=frontend /app/frontend/dist /app/frontend/dist
COPY THIRD_PARTY_LICENSES.md /app/THIRD_PARTY_LICENSES.md
RUN useradd --create-home --uid 10001 estimator \
    && mkdir -p /data /backups && chown estimator:estimator /data /backups \
    && chmod 0755 /usr/local/bin/estimator-backup-loop
USER estimator
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
# Last, so a new commit only changes this metadata: every layer above (system packages, Python
# packages, the OCR self-check) stays cached between upgrades. deploy/ctl.sh compares the
# revision label with the checkout.
ARG APP_REVISION=unknown
# The release it was built from ('git describe --tags', set by deploy/ctl.sh): the version the
# app reports (status, /api/health, the user menu).
ARG APP_RELEASE=""
ENV APP_RELEASE=${APP_RELEASE}
LABEL org.opencontainers.image.title="Estimator" \
      org.opencontainers.image.description="AI-assisted quantity takeoff for plumbing and mechanical piping drawings" \
      org.opencontainers.image.revision="${APP_REVISION}" \
      org.opencontainers.image.version="${APP_RELEASE}"
