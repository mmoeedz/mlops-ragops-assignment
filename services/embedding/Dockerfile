# Build context: repository root
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    SERVICE_NAME=embedding FASTEMBED_CACHE=/models PYTHONPATH=/app/common
WORKDIR /app

COPY services/embedding/requirements.txt .
RUN pip install -r requirements.txt

# Bake the open-source models into the image: replicas start fast and need no internet.
RUN python -c "from fastembed import TextEmbedding, SparseTextEmbedding; \
TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models'); \
SparseTextEmbedding('Qdrant/bm25', cache_dir='/models')"

COPY common /app/common
COPY services/embedding/app.py .

RUN useradd -m app && chown -R app /models
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "10"]
