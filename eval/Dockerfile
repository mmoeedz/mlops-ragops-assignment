# Evaluation worker image (Ragas). Build context: repository root.
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /eval
COPY eval/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
COPY eval/ /eval/
CMD ["python", "run_eval.py", "--label", "baseline"]
