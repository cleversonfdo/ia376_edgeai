FROM python:3.12-slim
WORKDIR /app
COPY infra/fog_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common/payload.py infra/fog_service/fog_service.py ./
CMD ["python", "-u", "fog_service.py"]
