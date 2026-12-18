FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# System deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc \
    libffi-dev \
    libssl-dev \
    ffmpeg \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-fra \
    wget \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy lockfile first for better caching
COPY requirements.txt .

# BuildKit cache mount is fine
# Up-to-date pip and setuptools first (security fixes), then the app's packages.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir --upgrade "pip>=26.2" "setuptools>=84.1" && \
    pip install --no-cache-dir -r requirements.txt

# Copy the rest
COPY . .

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8000/health || exit 1

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


