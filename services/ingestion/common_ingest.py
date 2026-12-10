"""Queue/state keys and Qdrant collection management shared by the ingestion
API and the workers."""
from __future__ import annotations

import json
import os
import re

from qdrant_client import models

QUEUE = "ingest:queue"
PROCESSING = "ingest:processing"
FAILED = "ingest:failed"
JOBS_INDEX = "ingest:jobs"

DEFAULT_COLLECTION = os.getenv("QDRANT_COLLECTION", "policies")
DEFAULT_CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "512"))
DEFAULT_OVERLAP = float(os.getenv("CHUNK_OVERLAP", "0.1"))
SHARDS = int(os.getenv("QDRANT_SHARDS", "3"))
REPLICATION = int(os.getenv("QDRANT_REPLICATION", "2"))
CATALOG_PATH = os.getenv("CATALOG_PATH", "/data/raw/catalog.json")


def job_key(job_id: str) -> str:
    return f"ingest:job:{job_id}"


def doc_key(collection: str, sha: str) -> str:
    return f"ingest:doc:{collection}:{sha}"


def catalog() -> dict:
    try:
        with open(CATALOG_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def doc_title(filename: str) -> tuple[str, str]:
    """Human-readable document title and product line for a file name."""
    entry = catalog().get(filename, {})
    if entry:
        return entry.get("title", filename), entry.get("product", "unknown")
    stem = re.sub(r"\.pdf$", "", filename, flags=re.I)
    stem = re.sub(r"^[0-9a-f]{8,}_", "", stem)  # uploaded-file prefix
    return re.sub(r"[-_]+", " ", stem).strip(), "unknown"


def ensure_collection(client, name: str, dim: int) -> None:
    if client.collection_exists(name):
        return
    try:
        client.create_collection(
            collection_name=name,
            vectors_config={"dense": models.VectorParams(size=dim, distance=models.Distance.COSINE)},
            sparse_vectors_config={"sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            shard_number=SHARDS,
            replication_factor=REPLICATION,
            write_consistency_factor=1,
        )
    except Exception as exc:  # another worker created it concurrently
        if "already exists" not in str(exc):
            raise
    for field in ("doc_hash", "doc_name", "doc_id", "file_name", "product"):
        try:
            client.create_payload_index(name, field, models.PayloadSchemaType.KEYWORD)
        except Exception:
            pass
