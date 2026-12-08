# Free-Ares — single-image deployment (free tier friendly).
FROM node:22-alpine AS web
WORKDIR /app
COPY web/package.json web/package-lock.json ./web/
RUN cd web && npm ci --no-audit --no-fund
COPY web ./web
COPY freeagent/server/static ./freeagent/server/static
RUN cd web && npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FREEAGENT_DATA_DIR=/data
WORKDIR /app
# bubblewrap is the isolation boundary for the local terminal: without it the
# server disables command execution and points users at the cloud computer.
# bwrap needs unprivileged user namespaces: the host must set
# kernel.unprivileged_userns_clone=1 (Debian/Ubuntu) and the runtime must not
# block clone(CLONE_NEWUSER) (Docker >= 20.10 allows it by default; older
# runtimes need --security-opt seccomp=unconfined). The server probes this at
# startup and reports the result in /api/health.
RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY freeagent ./freeagent
COPY --from=web /app/freeagent/server/static ./freeagent/server/static
RUN useradd --create-home app && mkdir -p /data && chown -R app:app /data
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "freeagent", "serve", "--host", "0.0.0.0", "--data-dir", "/data"]
