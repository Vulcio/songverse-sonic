"""Sheet music PDFs turned into MusicXML (issue #28), by a converter that runs beside this server.

The converter (scores/, AGPL-3.0) is a separate program with its own image: this file only sends it a PDF
and reads its answer. Off unless DEMUX_SCORES_URL says where it is.
"""
from __future__ import annotations

import os
import time

import httpx

URL = os.getenv("DEMUX_SCORES_URL", "").strip().rstrip("/")
KEY = os.getenv("DEMUX_SCORES_KEY", "").strip()
# Longer than the converter's own limit (SCORES_TIMEOUT_SECONDS, 900), so its message arrives.
TIMEOUT = float(os.getenv("DEMUX_SCORES_TIMEOUT_SECONDS", "960"))
MAX_UPLOAD = int(os.getenv("DEMUX_SCORES_MAX_UPLOAD_MB", "50")) * 1024 * 1024
MAX_CHORDPRO_BYTES = 256 * 1024
CHECK_EVERY = 30.0

_converter: dict | None = None
_checked_at = float("-inf")


class NotConverted(Exception):
    """Why a PDF gave no sheet, in words for the client."""


def _client(timeout: httpx.Timeout) -> httpx.Client:
    # The converter is on the server's own network: never through a proxy.
    return httpx.Client(timeout=timeout, trust_env=False, headers={"X-API-Key": KEY} if KEY else {})


def converter() -> dict | None:
    """The converter's name and version, or None when it doesn't answer; asked again every 30 seconds."""
    global _converter, _checked_at
    if not URL:
        return None
    if time.monotonic() - _checked_at > CHECK_EVERY:
        try:
            with _client(httpx.Timeout(2.0)) as client:
                answer = client.get(f"{URL}/health")
                answer.raise_for_status()
                found = answer.json()["converter"]
                _converter = {"name": str(found["name"]), "version": int(found["version"])}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            _converter = None
        _checked_at = time.monotonic()
    return _converter


def info() -> dict:
    """What /health and /models say (since 1.12)."""
    found = converter()
    return {"enabled": bool(URL), "available": found is not None, "converter": found}


def convert(pdf: bytes, name: str, chordpro: str | None) -> dict:
    """The converter's answer: converter, musicxml and review. NotConverted says why there is none."""
    data = {"name": name}
    if chordpro and chordpro.strip():
        data["chordpro"] = chordpro
    try:
        with _client(httpx.Timeout(TIMEOUT, connect=10.0)) as client:
            answer = client.post(f"{URL}/convert", data=data, files={"file": ("score.pdf", pdf, "application/pdf")})
    except httpx.TimeoutException as exc:
        raise NotConverted("The sheet music converter took too long") from exc
    except httpx.HTTPError as exc:
        raise NotConverted("The sheet music converter can't be reached") from exc
    try:
        body = answer.json()
    except ValueError:
        body = None
    if answer.status_code != 200:
        said = body.get("detail") if isinstance(body, dict) else None
        raise NotConverted(said if isinstance(said, str) else f"The sheet music converter answered {answer.status_code}")
    if (not isinstance(body, dict) or not isinstance(body.get("musicxml"), str)
            or not isinstance(body.get("review"), dict) or not isinstance(body.get("converter"), dict)):
        raise NotConverted("The sheet music converter's answer can't be read")
    return body
