# Stage 1: build the DataGram web app (React + TypeScript) into src/dragdata/static/app.
# Node exists only in this stage; the runtime image stays Python-only.
FROM node:22-slim AS web
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Apply Debian security updates published after the base image was built
# (the Trivy gate in CI found fixed glibc, OpenSSL and zstd advisories).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=web /build/src/dragdata/static/app ./src/dragdata/static/app

# The source commit reported by /health. CI passes --build-arg BUILD_COMMIT=<sha>; hosts that
# set their own variable (Render's RENDER_GIT_COMMIT) are used when this stays "unknown".
ARG BUILD_COMMIT=unknown
ENV DRAGDATA_BUILD_COMMIT=${BUILD_COMMIT}

# The base image bundles pip 24.0 and setuptools 79.0.1, which carry published
# advisories (fixed in pip 26.2 and setuptools 84.1); upgrade them before installing.
# pip is then removed: the API never uses it at runtime, and its vendored code
# (declared in pip's own SBOM) only adds attack surface to the running image.
RUN python -m pip install --no-cache-dir --upgrade "pip>=26.2" "setuptools>=84.1" \
    && python -m pip install --no-cache-dir . \
    && python -m pip uninstall --yes pip \
    && useradd --system --uid 10001 --no-create-home dragdata \
    && install -d -o dragdata -m 700 /data /keys

# /data and /keys stay empty here. compose.datagram.yml puts a volume on each, which takes its owner from them.
USER dragdata

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"

CMD ["uvicorn", "dragdata.api:app", "--host", "0.0.0.0", "--port", "8000"]
