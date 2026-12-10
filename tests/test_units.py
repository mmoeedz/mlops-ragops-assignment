"""Unit tests (no Docker needed): chunking, prompt building, abstention parsing,
log masking, resilient HTTP retries, gateway orchestration with fakes."""
import asyncio
import importlib
import json
import logging
import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "services" / "ingestion"), str(ROOT / "services" / "generation"),
                str(ROOT / "services" / "gateway")]


# ---------------------------------------------------------------- chunking
class CharEncoder:
    """Deterministic stand-in for tiktoken: 1 token = 1 character."""

    def encode(self, s):
        return [ord(c) for c in s]

    def decode(self, ids):
        return "".join(chr(i) for i in ids)


def test_chunking_size_overlap_and_metadata():
    from chunking import chunk_pages
    pages = [(1, "INTRODUCTION\n" + "a" * 300), (2, "SECTION 2 EXCLUSIONS\n" + "b" * 300)]
    chunks = chunk_pages(pages, CharEncoder(), chunk_size=100, overlap=0.2)
    assert all(c.n_tokens <= 100 for c in chunks)
    assert chunks[0].page == 1 and chunks[-1].page == 2
    assert any("EXCLUSIONS" in c.section for c in chunks)
    # 20% overlap -> consecutive windows start 80 tokens apart, so coverage has no gaps
    assert "".join(c.text for c in chunks).count("b") >= 300


def test_chunking_zero_overlap_has_no_duplicated_text():
    from chunking import chunk_pages
    chunks = chunk_pages([(1, "x" * 400)], CharEncoder(), chunk_size=100, overlap=0.0)
    # 400 chars; the trailing whitespace-only window (the newline token) is dropped
    assert [c.n_tokens for c in chunks] == [100, 100, 100, 100]


def test_chunking_rejects_bad_params():
    from chunking import chunk_pages
    with pytest.raises(ValueError):
        chunk_pages([(1, "x")], CharEncoder(), chunk_size=4)
    with pytest.raises(ValueError):
        chunk_pages([(1, "x" * 100)], CharEncoder(), chunk_size=64, overlap=1.0)


def test_clean_text_and_heading_detection():
    from chunking import clean_text, is_heading
    assert clean_text("excep-\ntion   text\n\n\n\nmore") == "exception text\n\nmore"
    assert is_heading("GENERAL EXCEPTIONS")
    assert is_heading("SECTION 1 - LOSS OR DAMAGE")
    assert not is_heading("The Company will indemnify the insured against loss or damage.")


def test_invalid_pdf_is_rejected():
    from parsing import InvalidDocument, parse_pdf
    with pytest.raises(InvalidDocument):
        parse_pdf(b"not a pdf at all")


# ---------------------------------------------------------------- logging
def test_json_logs_mask_credentials(capsys):
    from rag_common import logging_setup
    logging_setup.setup_logging("INFO")
    lg = logging.getLogger("t")
    logging_setup.log(lg, logging.INFO, "hello", api_key="sk-secret", authorization="Bearer x", doc_ids=["a"])
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["api_key"] == "***" and line["authorization"] == "***"
    assert line["doc_ids"] == ["a"] and {"ts", "service", "request_id", "level"} <= set(line)
    assert "sk-secret" not in json.dumps(line)


# ---------------------------------------------------------------- generation
def test_prompt_and_abstention_helpers():
    gen = importlib.import_module("app")  # services/generation/app.py (first match on sys.path)
    ctxs = [gen.Context(text="Flood is covered.", doc_name="Motor", page=1, section="SECTION 1")]
    p = gen.build_prompt("Is flood covered?", ctxs)
    assert "[1] Source: Motor, page 1" in p and "Question: Is flood covered?" in p
    assert "(no relevant passages were found)" in gen.build_prompt("q", [])
    assert gen.is_abstention(gen.ABSTAIN_TEXT)
    assert not gen.is_abstention("Yes, flood is covered [1].")


# ---------------------------------------------------------------- http retries
def test_post_json_retries_then_succeeds_and_is_bounded():
    from rag_common.http import UpstreamError, post_json
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, json={"ok": True})

    async def run(retries):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await post_json(c, "http://x/y", {}, target="t", retries=retries, backoff=0.001)

    assert asyncio.run(run(2)) == {"ok": True}
    calls["n"] = -100  # always 503 -> must give up after retries+1 attempts
    with pytest.raises(UpstreamError):
        asyncio.run(run(2))
    assert calls["n"] == -97


def test_post_json_does_not_retry_client_errors():
    from rag_common.http import UpstreamError, post_json
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(422, text="bad")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await post_json(c, "http://x/y", {}, target="t", retries=3, backoff=0.001)

    with pytest.raises(UpstreamError):
        asyncio.run(run())
    assert calls["n"] == 1
