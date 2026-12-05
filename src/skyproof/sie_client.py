"""SIE client setup. Works with SIE Serverless (SIE_API_KEY) or SIE Cluster/Local (SIE_BASE_URL).

Mirrors the setup used in the Superlinked cookbook recipes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv
from sie_sdk import SIEClient


@dataclass(frozen=True)
class Models:
    embed: str = "Qwen/Qwen3-Embedding-4B"
    rerank: str = "Qwen/Qwen3-Reranker-4B"


def load_models() -> Models:
    return Models(
        embed=os.environ.get("SKYPROOF_EMBED_MODEL", Models.embed),
        rerank=os.environ.get("SKYPROOF_RERANK_MODEL", Models.rerank),
    )


def make_client(timeout_s: float = 300.0) -> SIEClient:
    """Build an SIE client from the environment (or a .env file)."""
    load_dotenv()
    api_key = os.environ.get("SIE_API_KEY", "").strip()
    base_url = os.environ.get("SIE_BASE_URL", "").strip()
    if not api_key and not base_url:
        raise RuntimeError("Set SIE_API_KEY (SIE Serverless) or SIE_BASE_URL (SIE Cluster/Local) in .env")
    return SIEClient(base_url=base_url or None, api_key=api_key or None, timeout_s=timeout_s)
