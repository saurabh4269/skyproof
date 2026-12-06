"""SIE connection. SIE is required: there is no silent fallback.

Backend selection, in order:
  1. --sie serverless, or an API key         -> SIE Serverless (the primary backend).
  2. --sie self_hosted, or SIE_BASE_URL set  -> a self-hosted sie-server (e.g. http://127.0.0.1:8080).
     SIE Serverless: Key from SIE_API_KEY, or from the file
     named by SIE_API_KEY_FILE, or from `.sie_key` next to the repo. The key is never printed or logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv
from sie_sdk import SIEClient

REPO = Path(__file__).resolve().parents[2]


class SIEUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Models:
    embed: str
    rerank: str
    decide: str
    extract: str
    plan: str | None = None   # an SIE generate model; None -> rule-based proposal from SIE value labels


@dataclass(frozen=True)
class Backend:
    kind: str          # self_hosted | serverless
    where: str         # URL, or "SIE Serverless"
    models: Models


def _api_key() -> str:
    key = os.environ.get("SIE_API_KEY", "").strip()
    if key:
        return key
    for p in (os.environ.get("SIE_API_KEY_FILE", ""), str(REPO.parent / ".sie_key"), str(REPO / ".sie_key")):
        if p and Path(p).is_file():
            key = Path(p).read_text(encoding="utf-8").strip()
            if key:
                return key
    return ""


def load_models(kind: str, path: Path = REPO / "sie_models.yaml") -> Models:
    profile = yaml.safe_load(path.read_text(encoding="utf-8"))[kind]
    return Models(**{k: os.environ.get(f"SKYPROOF_{k.upper()}_MODEL", v) for k, v in profile.items()})


def connect(prefer: str | None = None, timeout_s: float = 900.0) -> tuple[SIEClient, Backend]:
    """Return a client and a description of the backend. Raises SIEUnavailable, never falls back."""
    load_dotenv(REPO / ".env")
    base_url = os.environ.get("SIE_BASE_URL", "").strip()
    key = _api_key()
    kind = prefer or ("serverless" if key else "self_hosted" if base_url else "")
    if kind == "self_hosted":
        if not base_url:
            raise SIEUnavailable("--sie self_hosted needs SIE_BASE_URL (e.g. http://127.0.0.1:8080)")
        import httpx

        try:
            httpx.get(base_url.rstrip("/") + "/readyz", timeout=5).raise_for_status()
        except Exception as exc:
            raise SIEUnavailable(f"self-hosted SIE at {base_url} is not ready: {exc}") from exc
        return SIEClient(base_url=base_url, timeout_s=timeout_s), Backend(kind, base_url, load_models(kind))
    if kind == "serverless":
        if not key:
            raise SIEUnavailable("SIE Serverless needs SIE_API_KEY, SIE_API_KEY_FILE or a .sie_key file")
        from sie_sdk.client._shared import SIE_SERVERLESS_BASE_URL

        # Explicit URL, so a stray SIE_BASE_URL can't send a serverless run to a local server.
        return (SIEClient(base_url=SIE_SERVERLESS_BASE_URL, api_key=key, timeout_s=timeout_s),
                Backend(kind, f"SIE Serverless ({SIE_SERVERLESS_BASE_URL})", load_models(kind)))
    raise SIEUnavailable(
        "skyproof needs SIE. Set SIE_BASE_URL for a self-hosted sie-server (pip install 'sie-server[local]' && "
        "sie-server serve), or provide an SIE Serverless key (console.superlinked.com)."
    )
