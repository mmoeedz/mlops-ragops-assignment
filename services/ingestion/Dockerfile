# Ingestion image: used by both the ingestion API and the worker pool.
# Build context: repository root.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    SERVICE_NAME=ingestion PYTHONPATH=/app/common TIKTOKEN_CACHE_DIR=/opt/tiktoken
WORKDIR /app

# Tesseract for OCR of scanned (image-only) policy PDFs
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY services/ingestion/requirements.txt .
RUN pip install -r requirements.txt \
 && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY common /app/common
COPY services/ingestion/*.py /app/

RUN useradd -m app && mkdir -p /data/incoming && chown -R app /data /opt/tiktoken
USER app
EXPOSE 8000 9100
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://localhost:%s/%s' % (('9100','metrics') if os.getenv('ROLE')=='worker' else ('8000','health')), timeout=3)"
# Default: API. Workers override the command with `python worker.py`.
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
