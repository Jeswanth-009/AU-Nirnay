FROM python:3.11-slim-bookworm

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
COPY eval/run_unseen_ipo_and_benchmark.py ./eval/run_unseen_ipo_and_benchmark.py
RUN touch ./eval/__init__.py && \
    mkdir -p data/tonbo data/substitutes data/uploads data/sandbox_demo artifacts/crops artifacts/charts && \
    chmod -R 777 /app/data /app/artifacts /app

# Hugging Face Spaces listens on port 7860 by default
EXPOSE 7860
CMD ["sh", "-c", "uvicorn backend.api_server:app --host 0.0.0.0 --port ${PORT:-7860}"]
