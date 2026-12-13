FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        mkvtoolnix \
        libudfread0 \
        tini \
        gosu \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir --no-deps .

COPY docker/entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && chmod 755 /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /config /media /output

ENV PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    MKV_HUB_CONTAINER=1 \
    MKV_HUB_HOST=0.0.0.0 \
    MKV_HUB_PORT=8080 \
    MKV_HUB_CONFIG=/config/config.json \
    MKV_HUB_MEDIA_DIR=/media \
    MKV_HUB_INPUT_DIR=/media \
    MKV_HUB_OUTPUT_DIR=/output

VOLUME ["/config", "/media", "/output"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["mkv-hub", "--web", "--no-open"]
