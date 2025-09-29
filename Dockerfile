# Use a slim Python base
FROM python:3.12-slim

# Create app dir
WORKDIR /app

# System deps (none needed, but keep layer for future)
RUN apt-get update && apt-get install -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Copy and install deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app
COPY app.py .

# Runtime env
ENV PYTHONUNBUFFERED=1
ENV PORT=8080

# Expose (Cloud Run uses $PORT)
EXPOSE 8080

# Start with gunicorn (prod server)
CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 app:app
