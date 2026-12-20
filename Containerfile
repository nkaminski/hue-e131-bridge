FROM docker.io/library/python:3.14-slim

ARG HUE_PYKIT_SPEC="https://github.com/nkaminski/hue-entertainment-pykit/archive/091aadbeaf364edbcfad1e240135967e13df6afc.tar.gz"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HUE_E131_DATA_DIR=/data

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir "${HUE_PYKIT_SPEC}" . \
    && rm -rf /app \
    && mkdir -p /data

WORKDIR /data
VOLUME ["/data"]

ENTRYPOINT ["hue-e131-bridge"]
CMD []
