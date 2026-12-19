FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY tvrecorder ./tvrecorder
RUN pip install --no-cache-dir .

ENV TZ=Europe/Berlin \
    TVREC_OUTPUT=/recordings \
    TVREC_DATA=/data \
    PYTHONUNBUFFERED=1
VOLUME ["/recordings", "/data"]
EXPOSE 8080

ENTRYPOINT ["tvrec"]
CMD ["daemon"]
