# ==============================================================
# CyberSentinel Backend — Dockerfile
# ==============================================================
# Builds the FastAPI backend container with all Python dependencies.
#
# This file lives in backend/ and is referenced by docker-compose.yml
# via: build: ./backend
#
# The container runs the Uvicorn ASGI server on port 8000, accepting
# connections from the LAN so agents on employee machines can reach it.
# ==============================================================

FROM python:3.11-slim

# System-level dependencies for psycopg2 (PostgreSQL driver)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies first (Docker layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create the screenshot storage directory
RUN mkdir -p /app/storage

# Expose the FastAPI server port
EXPOSE 8000

# Health check: hit the /health endpoint every 30s
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Launch Uvicorn with production settings
# --host 0.0.0.0 binds to all interfaces so the container is reachable
# --workers 1 because WebSocket connections are stateful (can't load-balance)
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
