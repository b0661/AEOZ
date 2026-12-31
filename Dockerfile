# syntax=docker/dockerfile:1.7
# Dockerfile

# Support both Home Assistant builds and standalone builds.
# Only Debian based images are supported (no Alpine).
ARG BUILD_FROM
ARG PYTHON_VERSION=3.13.18
# Keep UV_VERSION in sync with .github/workflows/pre-commit.yml and ai/Dockerfile.
ARG UV_VERSION=0.13.15
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# Builder and runtime share the same base so the copied virtualenv is ABI-safe.
# If BUILD_FROM is set (Home Assistant), use it; otherwise use python-slim.
FROM ${BUILD_FROM:-python:${PYTHON_VERSION}-slim} AS builder

# uv: pinned, copied as a static binary (no extra Python packages installed).
COPY --from=uv /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /opt/aeoz

# Build toolchain for the numpy/scipy/pandas/matplotlib stack. python3 is
# explicit because the Home Assistant base image ships without it.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    gcc g++ gfortran \
    libopenblas-dev liblapack-dev \
    && rm -rf /var/lib/apt/lists/*

# Resolve and install dependencies from the lock file first. This layer stays
# cached as long as pyproject.toml / uv.lock are unchanged.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Project sources (pyproject reads the version from aeoz.core.version).
COPY src/ ./src
# Home Assistant supplies BUILD_VERSION from config.yaml. Use it for the
# installed package as well as the dashboard when building an add-on.
ARG BUILD_VERSION=dev
ENV AEOZ_BUILD_VERSION=${BUILD_VERSION}

# Install the project itself. Editable, because aeoz.core.version
# requires the src/aeoz layout at runtime; the runtime stage copies
# src/ back in.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev


FROM ${BUILD_FROM:-python:${PYTHON_VERSION}-slim} AS runtime

ENV AEOZ_DIR="/opt/AEOZ"
# Create persistent data directory similar to home assistant add-on
# - AEOZ_DATA_DIR: Persistent data directory
# - MPLCONFIGDIR: user customizations to Mathplotlib
ENV AEOZ_DATA_DIR="/data"
ENV AEOZ_CACHE_DIR="${AEOZ_DATA_DIR}/cache"
# Written by EOS after resolving its startup configuration.
ENV AEOZ_HEALTHCHECK_PORT_FILE="${AEOZ_CACHE_DIR}/eos-healthcheck-port"
ENV AEOZ_OUTPUT_DIR="${AEOZ_DATA_DIR}/output"
ENV AEOZ_CONFIG_DIR="${AEOZ_DATA_DIR}/config"
ENV MPLCONFIGDIR="${AEOZ_DATA_DIR}/mplconfigdir"

# Overwrite when starting the container in a production environment
ENV AEOZ_SERVER__AEOZDASH_SESSKEY=s3cr3t
# AEOZdash must listen on all interfaces so HA ingress can reach it.
# server.aeozdash.host defaults to 127.0.0.1 (not None), so it does not
# inherit --host 0.0.0.0 from the CLI.
ENV AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0

# Set environment variables to reduce threading needs
ENV OPENBLAS_NUM_THREADS=1
ENV OMP_NUM_THREADS=1
ENV MKL_NUM_THREADS=1
ENV PIP_PROGRESS_BAR=off
ENV PIP_NO_COLOR=1

# Generic environment
ENV LANG=C.UTF-8
ENV VENV_PATH=/opt/venv
# - Use .venv for python commands
ENV PATH="$VENV_PATH/bin:$PATH"

WORKDIR ${AEOZ_DIR}

# Runtime shared libraries only (no -dev packages, no compilers). Create the eos
# user and the persistent data directories with eos ownership.
RUN apt-get update && apt-get install -y --no-install-recommends \
    adduser python3 libopenblas0 liblapack3 \
    && adduser --system --group --no-create-home eos \
    && mkdir -p "${AEOZ_DATA_DIR}" "${AEOZ_CACHE_DIR}" "${AEOZ_OUTPUT_DIR}" "${AEOZ_CONFIG_DIR}" "${MPLCONFIGDIR}" \
    && chown -R eos:eos "${AEOZ_DATA_DIR}" \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
# Editable install: the venv only points at the source tree, so it must be present.
COPY src/ ./src

# Supplied by Home Assistant, docker-compose and CI; "dev" marks an
# unversioned local build. CI stamps org.opencontainers.image.version via
# docker/metadata-action, so it is not set here.
ARG BUILD_VERSION=dev

LABEL \
    io.hass.version="${BUILD_VERSION}" \
    io.hass.type="addon" \
    io.hass.arch="aarch64|amd64" \
    source="https://github.com/b0661/AEOZ" \
    org.opencontainers.image.source="https://github.com/b0661/AEOZ" \
    org.opencontainers.image.licenses="Apache-2.0" \
    org.opencontainers.image.description="AEOZ ${BUILD_VERSION}"

ENV AEOZ_BUILD_VERSION=${BUILD_VERSION}

ENTRYPOINT []

EXPOSE 8603
EXPOSE 8604

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "aeoz.server.containerhealthcheck"]

# Ensure the AEOZ application binds to 0.0.0.0
# EOS is started with root privileges. EOS will drop root privileges and switch to user eos.
CMD ["python", "-m", "aeoz.applications.aeoz.main", "--host", "0.0.0.0", "--run_as_user", "eos"]

# Persistent data
# (Not recognized by home assistant add-on management, but there we have /data anyway)
VOLUME ["${AEOZ_DATA_DIR}"]
