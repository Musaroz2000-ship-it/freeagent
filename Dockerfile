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
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY freeagent ./freeagent
COPY --from=web /app/freeagent/server/static ./freeagent/server/static
RUN useradd --create-home app && mkdir -p /data && chown -R app:app /data
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "freeagent", "serve", "--host", "0.0.0.0", "--data-dir", "/data"]
