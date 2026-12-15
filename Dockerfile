# syntax=docker/dockerfile:1
# Container image for the ShopStack API tier.
#
#   docker build -t shopstack-api:dev .        (or: make image)
#
# Two stages: "build" installs the pinned dependencies and the service into a
# virtual environment; "runtime" copies only that environment onto a clean slim
# image and runs it as a non-root user. No compilers, caches or source tree ship.
#
# One image, several commands (the same artifact everywhere):
#   default                        serve the API on :8000
#   python -m shopstack_api migrate   apply database migrations (run once per release,
#                                     before the new version starts: Compose service,
#                                     Kubernetes Job or Helm hook)
#   python -m shopstack_api seed      load the sample catalog

ARG PYTHON_IMAGE=python:3.13-slim-trixie

# ---------------------------------------------------------------- build
# The tag is pinned in ARG PYTHON_IMAGE above; hadolint cannot see through the ARG.
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH
RUN python -m venv /opt/venv

WORKDIR /src
# Dependencies first: this layer is reused until requirements.txt changes.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Then the service itself, built as a wheel and installed without dependencies
# (they are already pinned above). pip itself is removed afterwards: the runtime
# image never installs anything, and less software means fewer CVEs to patch.
COPY pyproject.toml LICENSE ./
COPY shopstack_api ./shopstack_api
RUN pip install --no-deps . \
    && pip uninstall --yes pip

# ---------------------------------------------------------------- runtime
# The tag is pinned in ARG PYTHON_IMAGE above; hadolint cannot see through the ARG.
# hadolint ignore=DL3006
FROM ${PYTHON_IMAGE} AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOG_FORMAT=json

# 1. Apply Debian security updates published since the base image was built
#    (the official image is rebuilt only every few weeks).
# 2. Remove the base image's own pip (and the pip wheel ensurepip keeps): the
#    service runs from /opt/venv and never installs packages at runtime, and
#    pip's vendored libraries are a recurring source of scanner findings.
# 3. Fixed numeric IDs so Kubernetes can enforce runAsNonRoot and volume ownership.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.*/ensurepip \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/data \
    && chown app:app /app/data

COPY --from=build /opt/venv /opt/venv

# Build metadata, set by CI (make image passes them too). Shown by /version.
# Declared after the slow layers: these values change on every build, and an
# ARG declared earlier would invalidate the cache of every RUN below it.
ARG APP_VERSION=""
ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown

LABEL org.opencontainers.image.title="shopstack-api" \
      org.opencontainers.image.description="ShopStack API tier (products, orders, order events)" \
      org.opencontainers.image.source="https://github.com/gopal-devops-labs/shopstack-api" \
      org.opencontainers.image.authors="Gopal Sudarsanam" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_TIME}"

ENV APP_VERSION=${APP_VERSION} \
    GIT_SHA=${GIT_SHA} \
    BUILD_TIME=${BUILD_TIME}

WORKDIR /app
USER 10001:10001
EXPOSE 8000

# The default SQLite database lives in /app/data (mount a volume to keep it).
# Set DATABASE_URL (or DATABASE_URL_FILE) for PostgreSQL.
# Exec form: uvicorn is PID 1 and receives SIGTERM for a graceful shutdown.
CMD ["uvicorn", "--factory", "shopstack_api.main:create_app", \
     "--host", "0.0.0.0", "--port", "8000", "--no-access-log", \
     "--timeout-graceful-shutdown", "20"]
