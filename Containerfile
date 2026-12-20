FROM docker.io/library/python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HUE_E131_DATA_DIR=/data

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && rm -rf /app \
    && mkdir -p /data

WORKDIR /data
VOLUME ["/data"]

ENTRYPOINT ["hue-e131-bridge"]
CMD []
