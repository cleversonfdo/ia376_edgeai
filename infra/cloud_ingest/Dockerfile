FROM python:3.12-slim
WORKDIR /app
COPY cloud_ingest/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cloud_ingest/cloud_ingest.py ./
CMD ["python", "-u", "cloud_ingest.py"]
