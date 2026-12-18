FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    XDG_CONFIG_HOME=/tmp \
    APP_MODE=SANDBOX \
    AU_DB_PATH=/app/data/au_nirnay.db

# Install Headless LibreOffice (Calc + Writer) and OpenCV/RapidOCR runtime libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-calc \
    libreoffice-writer \
    fonts-dejavu-core \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY config/ ./config/
RUN mkdir -p data/tonbo data/substitutes data/uploads data/sandbox_demo artifacts/crops artifacts/charts
COPY data/tonbo/ ./data/tonbo/

# Pre-bake the Sandbox DB at build time, then lock down permissions and switch to non-root appuser
RUN APP_MODE=SANDBOX python -c "from backend.bootstrap_sandbox import bootstrap_if_empty; print(bootstrap_if_empty('SANDBOX'))" \
    && useradd -m -u 10001 -s /usr/sbin/nologin appuser \
    && chown -R root:root /app \
    && chmod -R a-w /app/backend /app/config \
    && chown -R appuser:appuser /app/data /app/artifacts \
    && (chown appuser:appuser /app/au_nirnay.db* 2>/dev/null || true) \
    && chmod -R 750 /app/data /app/artifacts

USER appuser
EXPOSE 7860

CMD ["sh", "-c", "uvicorn backend.api_server:app --host 0.0.0.0 --port ${PORT:-7860}"]
