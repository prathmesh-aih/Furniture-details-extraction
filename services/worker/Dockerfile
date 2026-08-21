FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libmupdf-dev \
    mupdf-tools \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY shared /app/shared
COPY costing /app/costing
COPY services/worker /app/services/worker

ENV PYTHONPATH="/app:/app/shared"

CMD ["python", "services/worker/worker.py"]
