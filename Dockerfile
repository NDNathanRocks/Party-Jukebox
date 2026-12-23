# ---- build the web app ----
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- python server ----
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install -r server/requirements.txt
COPY server/ server/
COPY --from=web /web/dist web/dist
WORKDIR /app/server
ENV STATIC_DIR=/app/web/dist
EXPOSE 8000
USER nobody
# One worker on purpose: the party state lives in memory (and is backed up to the home agent).
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --ws-max-size 4194304 --ws-ping-interval 20 --ws-ping-timeout 30 --timeout-keep-alive 30"]
