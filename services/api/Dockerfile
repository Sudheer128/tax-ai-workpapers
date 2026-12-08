# API image for the hosted demo (Render free tier) and other container hosts.
# Build from the repo root: docker build -f services/api/Dockerfile .
# The repo layout is kept (services/api, packages, corpus) because the API finds rule packs, templates and the
# research corpus relative to the repo root.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app/services/api

COPY services/api/requirements.txt .
RUN pip install -r requirements.txt

COPY packages/rulepacks /app/packages/rulepacks
COPY packages/templates /app/packages/templates
COPY corpus /app/corpus
COPY services/api/pyproject.toml ./
COPY services/api/taxai ./taxai

# Schema bootstrap (idempotent, runs as the owner role) then the API on the host's $PORT.
CMD python -m taxai.migrate && exec uvicorn taxai.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips="*"
