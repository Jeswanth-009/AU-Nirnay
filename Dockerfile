FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    XDG_CONFIG_HOME=/tmp \
    APP_MODE=SANDBOX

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

# Pre-bake the 3-document Sandbox deal (APEX-AERO-2026) at build time so Render 512MB runtime
# boots in ~4 seconds with zero OOM risk and all 3 charts + LibreOffice parity ready on disk
RUN APP_MODE=SANDBOX python -c "from backend.bootstrap_sandbox import bootstrap_if_empty; print(bootstrap_if_empty('SANDBOX'))" \
    && chmod -R 777 /app/data /app/artifacts /app

EXPOSE 7860

CMD ["sh", "-c", "uvicorn backend.api_server:app --host 0.0.0.0 --port ${PORT:-7860}"]
