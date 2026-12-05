FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Taipei \
    PORT=8080 \
    WIDTH=1680 \
    HEIGHT=1264 \
    ROTATE=0 \
    LOCATION_NAME=臺北市 \
    MORNING_HOUR=8 \
    NOON_HOUR=12 \
    OFFWORK_HOUR=19 \
    HOURLY_SLOTS=12 \
    CACHE_TTL_SECONDS=900

# Install Traditional Chinese Noto Sans CJK fonts and timezone data
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-cjk \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Run as non-root user
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /srv/app
USER appuser

EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)" || exit 1

CMD ["python", "-m", "app.server"]
