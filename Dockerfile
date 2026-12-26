# Bot modular de Discord — imagen mínima (un solo proceso, SQLite en volumen)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY bot ./bot
RUN pip install . && mkdir -p data

# El token va por entorno (nunca en la imagen):
#   docker run --env-file .env -v botdata:/app/data -v ./config.toml:/app/config.toml:ro discord-bot-general
CMD ["python", "-m", "bot"]
