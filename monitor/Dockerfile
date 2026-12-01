FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create data directory
RUN mkdir -p /app/data /app/public/data/idle-compute/history

# Expose API port
EXPOSE 8000

# Default command runs the API server
# Override with `docker run ... python -m monitor.pipeline` to run pipeline
CMD ["python", "-m", "monitor.api.main"]
