# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# buddy-agent-auth is a pre-release in this repository and 0.1.2 is not yet on PyPI,
# so build it from the in-repo source. buddy-agent-checkin 0.1.3 requires
# buddy-agent-auth>=0.1.2, so --no-deps avoids dependency resolution.
# Cache wheels for the remaining runtime dependencies so the runtime image needs no build toolchain.
COPY packages/buddy-agent-auth ./packages/buddy-agent-auth
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels --no-deps \
        ./packages/buddy-agent-auth \
        "buddy-agent-checkin[workbuddy]==0.1.3" \
        . \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels \
        "fastapi>=0.104.0" \
        "uvicorn>=0.24.0" \
        "httpx[socks]>=0.25.0" \
        "cryptography>=41.0" \
        "requests>=2.31.0" \
        "tiktoken>=0.12,<1"


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Keep all runtime data (~/.workbuddy2api, ~/.traeapi, ~/.qoder) under the mountable /data directory.
    HOME=/data \
    TZ=Asia/Shanghai \
    CODEBUDDY_PROXY_HOST=0.0.0.0 \
    CODEBUDDY_PROXY_PORT=8787 \
    CODEBUDDY_ACCOUNTS_DIR=/data/accounts \
    CODEBUDDY_PROXY_LOG_FILE=/data/logs/codebuddy-proxy.jsonl \
    CODEBUDDY_DESENSITIZE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --home-dir /home/app app \
    && mkdir -p /data/accounts /data/logs \
    && chown -R app:app /data

WORKDIR /app
COPY --from=build /wheels /wheels
RUN python -m pip install --no-cache-dir --no-deps /wheels/*.whl \
    && rm -rf /wheels

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh

USER app
EXPOSE 8787
# The port can be overridden with CODEBUDDY_PROXY_PORT; probe the container loopback address.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('CODEBUDDY_PROXY_PORT', '8787'), timeout=4)"

ENTRYPOINT ["docker-entrypoint.sh"]
