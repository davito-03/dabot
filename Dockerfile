# Versión exacta: una reconstrucción no puede traer otra cosa sin querer.
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils ffmpeg libopus0 gosu quickjs \
    && curl -fsSL https://nodejs.org/dist/v22.21.0/node-v22.21.0-linux-x64.tar.xz | tar -xJ -C /usr/local --strip-components=1 \
    && apt-get purge -y curl xz-utils && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/* \
    && adduser --disabled-password --gecos "" --uid 1000 dabot

COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
# Si la voz no puede funcionar con lo instalado, la imagen no se construye.
RUN python -c "import davey, discord, nacl; discord.opus.load_opus('libopus.so.0'); assert davey.DAVE_PROTOCOL_VERSION >= 1"

COPY . .
RUN chmod +x docker-entrypoint.sh start.sh \
    && mkdir -p /app/data /app/logs \
    && chown -R dabot:dabot /app

ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["python", "main.py"]
