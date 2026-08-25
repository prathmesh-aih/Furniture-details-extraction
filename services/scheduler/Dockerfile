FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/scheduler /app/services/scheduler

CMD ["python", "services/scheduler/scheduler.py"]
