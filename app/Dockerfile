FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
RUN pip install --no-cache-dir openpyxl==3.1.5

COPY . /app

# Qué corre lo decide SERVICIO (tablero | telegram | ia; ver arranque.py). Un `command:` o un `healthcheck:` del compose siguen mandando sobre estos.
ENV SERVICIO=tablero \
    TZ=America/Mexico_City

EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 CMD ["python", "salud.py"]
CMD ["python", "arranque.py"]
