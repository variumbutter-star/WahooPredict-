FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY spread_logger.py .

CMD ["python3", "spread_logger.py"]
