FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TRADEVIDY_CLOUD=true \
    TRADEVIDY_DB_PATH=:memory:

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY tradevidy ./tradevidy
COPY scripts ./scripts

# One-shot by default. Override for the webhook executor:
#   docker run ... python scripts/webhook_server.py --port 8080
ENTRYPOINT ["python"]
CMD ["-m", "tradevidy.engine", "--once"]
