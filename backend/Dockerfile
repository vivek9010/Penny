FROM python:3.12-slim
WORKDIR /app
COPY requirements-lock.txt .
RUN pip install --timeout 180 --retries 5 --require-hashes -r requirements-lock.txt
COPY . .
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
