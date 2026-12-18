FROM node:24.24.0-alpine3.25@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS node-source
FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS frontend-builder
RUN apk upgrade --no-cache && apk add --no-cache libstdc++ ca-certificates 'busybox>=1.38.0-r13'
COPY --from=node-source /usr/local/bin/node /usr/local/bin/node
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
COPY frontend/vendor/ ./vendor/
# Use the lock and its integrity hashes. No lifecycle scripts or global npm installation.
RUN --mount=type=bind,from=node-source,source=/usr/local/lib/node_modules/npm,target=/opt/npm,ro \
    --mount=type=tmpfs,target=/root/.npm \
    node /opt/npm/bin/npm-cli.js ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
ARG VITE_API_BASE_URL=/api/v1/workbench
ARG VITE_PLANNING_YEAR=2027
ARG VITE_LOGIN_EMAIL_EDITABLE=false

ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_PLANNING_YEAR=${VITE_PLANNING_YEAR} \
    VITE_LOGIN_EMAIL_EDITABLE=${VITE_LOGIN_EMAIL_EDITABLE}

RUN node node_modules/typescript/bin/tsc -b && node node_modules/vite/bin/vite.js build && node scripts/check-bundle.mjs

# An optional named build context supplies checked wheels for air-gapped builds.
FROM scratch AS wheelhouse
FROM python:3.11.18-alpine3.25@sha256:66efe2080936ef8bc36355278e0df15159d1287a020af34176d0079e9b8d4586 AS python-base
RUN apk upgrade --no-cache && apk add --no-cache ca-certificates tzdata libstdc++ 'busybox>=1.38.0-r13'

FROM python-base AS python-deps
WORKDIR /deps
COPY backend/requirements.txt backend/constraints.txt ./
ARG PIP_NO_INDEX=0
RUN --mount=type=bind,from=wheelhouse,target=/wheels,ro \
    python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    --ignore-installed --prefix=/install --find-links=/wheels -r requirements.txt

FROM python-base AS runtime
ARG APP_REVISION=unknown
LABEL org.opencontainers.image.title="shell-forecast" \
      org.opencontainers.image.revision="${APP_REVISION}"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app/backend
# Do not ship installers or their bundled HTTP/archive libraries.
RUN python -m pip uninstall --yes setuptools wheel pip \
    && rm -rf /usr/local/lib/python3.11/ensurepip \
    && addgroup -S -g 10001 app && adduser -S -D -H -u 10001 -G app app
COPY --from=python-deps /install/ /usr/local/
COPY backend/requirements.txt backend/constraints.txt ./
COPY --chown=app:app backend/src ./src
COPY --chown=app:app backend/migrations ./migrations
COPY --chown=app:app backend/alembic.ini ./alembic.ini
COPY --chown=app:app backend/scripts ./scripts
COPY --chown=app:app backend/docs ./docs
COPY --from=frontend-builder --chown=app:app /build/frontend/dist /app/frontend/dist

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
