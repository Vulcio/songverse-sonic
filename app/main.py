from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urljoin, urlparse, urlunparse
from zoneinfo import ZoneInfo

import boto3
import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, HttpUrl

import analysis
import scores

DATA_DIR = Path(os.getenv("DEMUX_DATA_DIR", "/var/lib/demucs-api"))
JOBS_DIR = DATA_DIR / "jobs"
SCORES_DIR = DATA_DIR / "scores"
DB_PATH = DATA_DIR / "jobs.db"
APP_DIR = Path(__file__).resolve().parent
# The API's version, as app/VERSION says (reported by /api/v1/health since 1.6).
VERSION = (APP_DIR / "VERSION").read_text().strip() if (APP_DIR / "VERSION").is_file() else "unknown"


def _api_key() -> str:
    """DEMUX_API_KEY, or the file DEMUX_API_KEY_FILE names (a Docker secret)."""
    key = os.getenv("DEMUX_API_KEY", "").strip()
    if not key and os.getenv("DEMUX_API_KEY_FILE"):
        key = Path(os.environ["DEMUX_API_KEY_FILE"]).read_text().strip()
    if not key:
        raise RuntimeError("Set DEMUX_API_KEY (or DEMUX_API_KEY_FILE)")
    return key


def _demucs_bin() -> str:
    """DEMUX_DEMUCS_BIN, else the demucs beside this Python (the LXC's venv, the image's), else on PATH."""
    configured = os.getenv("DEMUX_DEMUCS_BIN")
    if configured:
        return configured
    beside = Path(sys.executable).parent / "demucs"
    return str(beside) if beside.exists() else (shutil.which("demucs") or "demucs")


API_KEY = _api_key()
DEMUCS_BIN = _demucs_bin()
DEFAULT_MODEL = os.getenv("DEMUX_DEFAULT_MODEL", "htdemucs")
DEFAULT_DEVICE = os.getenv("DEMUX_DEVICE", "cpu").lower()
ALLOWED_DEVICES = {
    x.strip().lower()
    for x in os.getenv("DEMUX_ALLOWED_DEVICES", DEFAULT_DEVICE).split(",")
    if x.strip()
}
CPU_JOBS = int(os.getenv("DEMUX_CPU_JOBS", "6"))
MAX_UPLOAD = int(os.getenv("DEMUX_MAX_UPLOAD_MB", "1024")) * 1024 * 1024
TTL_HOURS = int(os.getenv("DEMUX_JOB_TTL_HOURS", "48"))
PUBLIC_BASE_URL = os.getenv("DEMUX_PUBLIC_BASE_URL", "").rstrip("/")
TIMEZONE = ZoneInfo(os.getenv("DEMUX_TIMEZONE", "Europe/Paris"))
HQ_START_HOUR = int(os.getenv("DEMUX_HQ_START_HOUR", "2"))
HQ_END_HOUR = int(os.getenv("DEMUX_HQ_END_HOUR", "7"))
HQ_DEFAULT_MODEL = os.getenv("DEMUX_HQ_DEFAULT_MODEL", "htdemucs_ft")
WEBHOOK_MAX_ATTEMPTS = int(os.getenv("DEMUX_WEBHOOK_MAX_ATTEMPTS", "5"))
WEBHOOK_TIMEOUT = float(os.getenv("DEMUX_WEBHOOK_TIMEOUT_SECONDS", "15"))
ALLOW_PRIVATE_SOURCE_URLS = os.getenv("DEMUX_ALLOW_PRIVATE_SOURCE_URLS", "true").lower() == "true"
ALLOW_PRIVATE_CALLBACK_URLS = os.getenv("DEMUX_ALLOW_PRIVATE_CALLBACK_URLS", "false").lower() == "true"

ALLOWED_MODELS = {
    "htdemucs", "htdemucs_ft", "htdemucs_6s", "hdemucs_mmi",
    "mdx", "mdx_extra", "mdx_q", "mdx_extra_q",
}
ALLOWED_TWO_STEMS = {"vocals", "drums", "bass", "other", "guitar", "piano"}

work_queue: asyncio.PriorityQueue[tuple[int, float, str, str]] = asyncio.PriorityQueue()
queued_work: set[tuple[str, str]] = set()
queue_lock = asyncio.Lock()


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _add_column(conn: sqlite3.Connection, columns: set[str], name: str, declaration: str) -> None:
    if name not in columns:
        conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")


def init_db() -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    SCORES_DIR.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT 'htdemucs',
                device TEXT NOT NULL DEFAULT 'cpu',
                two_stems TEXT,
                source_name TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                error TEXT,
                r2_json TEXT
            )
        """)
        columns = {r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        additions = {
            "fast_model": "TEXT NOT NULL DEFAULT 'htdemucs'",
            "fast_device": "TEXT NOT NULL DEFAULT 'cpu'",
            "fast_status": "TEXT NOT NULL DEFAULT 'queued'",
            "fast_completed_at": "REAL",
            "fast_r2_json": "TEXT",
            "hq_enabled": "INTEGER NOT NULL DEFAULT 0",
            "hq_model": "TEXT",
            "hq_device": "TEXT",
            "hq_status": "TEXT NOT NULL DEFAULT 'disabled'",
            "hq_not_before": "REAL",
            "hq_completed_at": "REAL",
            "hq_r2_json": "TEXT",
            "analysis_json": "TEXT",
            "callback_url": "TEXT",
            "callback_secret": "TEXT",
            # 0: an analysis-only job (since 1.8, issue #7): no Demucs, the recording analysed as it is.
            "separate": "INTEGER NOT NULL DEFAULT 1",
        }
        for name, declaration in additions.items():
            _add_column(conn, columns, name, declaration)

        # Migrate v1.x rows into the staged model.
        conn.execute("UPDATE jobs SET fast_model=model WHERE fast_model IS NULL OR fast_model='' ")
        conn.execute("UPDATE jobs SET fast_device=device WHERE fast_device IS NULL OR fast_device='' ")
        conn.execute("UPDATE jobs SET fast_status=status WHERE fast_status IS NULL OR fast_status='' ")
        conn.execute("UPDATE jobs SET fast_r2_json=r2_json WHERE fast_r2_json IS NULL AND r2_json IS NOT NULL")
        conn.execute("UPDATE jobs SET fast_status='queued',status='queued' WHERE fast_status='processing'")
        conn.execute("UPDATE jobs SET hq_status='scheduled' WHERE hq_enabled=1 AND hq_status='processing'")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                event TEXT NOT NULL,
                url TEXT NOT NULL,
                secret TEXT,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL,
                last_error TEXT,
                created_at REAL NOT NULL,
                delivered_at REAL
            )
        """)
        # Sheet music PDFs (since 1.12, issue #28); their webhooks are in notifications, by their id.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                source_name TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                completed_at REAL,
                error TEXT,
                converter_json TEXT,
                callback_url TEXT,
                callback_secret TEXT
            )
        """)
        conn.execute("UPDATE scores SET status='queued' WHERE status='processing'")


def auth(x_api_key: Annotated[str | None, Header()] = None) -> None:
    if not x_api_key or not secrets.compare_digest(x_api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key")


def get_job(job_id: str) -> sqlite3.Row:
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Job not found")
    return row


def public_url(path: str) -> str:
    return f"{PUBLIC_BASE_URL}{path}" if PUBLIC_BASE_URL else path


def result_dir(job_id: str, quality: str) -> Path:
    return JOBS_DIR / job_id / "result" / quality


def result_files(job_id: str, quality: str) -> list[Path]:
    root = result_dir(job_id, quality)
    return sorted([p for p in root.glob("*.*") if p.is_file()]) if root.exists() else []


def stage_public(row: sqlite3.Row, quality: Literal["fast", "hq"]) -> dict:
    status = row[f"{quality}_status"]
    files = [
        {
            "name": p.name,
            "download_url": public_url(f"/api/v1/jobs/{row['id']}/files/{quality}/{p.name}"),
        }
        for p in result_files(row["id"], quality)
    ]
    r2_raw = row[f"{quality}_r2_json"]
    output = {
        "status": status,
        "model": row[f"{quality}_model"],
        "device": row[f"{quality}_device"],
        "files": files,
        "r2": json.loads(r2_raw) if r2_raw else None,
    }
    if quality == "fast":
        output["completed_at"] = row["fast_completed_at"]
    else:
        output["enabled"] = bool(row["hq_enabled"])
        output["not_before"] = row["hq_not_before"]
        output["not_before_iso"] = (
            datetime.fromtimestamp(row["hq_not_before"], TIMEZONE).isoformat()
            if row["hq_not_before"] else None
        )
        output["completed_at"] = row["hq_completed_at"]
    return output


def public_analysis(row: sqlite3.Row) -> dict | None:
    raw = row["analysis_json"]
    if not raw:
        return None
    try:
        return analysis.sanitize_analysis(json.loads(raw))
    except ValueError:
        return None


def public_job(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "status": row["status"],
        "source_name": row["source_name"],
        "two_stems": row["two_stems"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "error": row["error"],
        "fast": stage_public(row, "fast"),
        "hq": stage_public(row, "hq"),
        "analysis": public_analysis(row),
        "callback_configured": bool(row["callback_url"]),
        "separate": bool(row["separate"]),
    }


def validate_model_device(model: str, device: str | None) -> str:
    if model not in ALLOWED_MODELS:
        raise HTTPException(400, f"Unsupported model: {model}")
    selected = (device or DEFAULT_DEVICE).lower()
    if selected not in ALLOWED_DEVICES:
        raise HTTPException(400, f"Device '{selected}' is not enabled on this worker")
    return selected


def validate_two_stems(two_stems: str | None) -> None:
    if two_stems and two_stems not in ALLOWED_TWO_STEMS:
        raise HTTPException(400, "Unsupported two_stems value")


def hq_window_open(now: datetime | None = None) -> bool:
    now = now or datetime.now(TIMEZONE)
    if HQ_START_HOUR == HQ_END_HOUR:
        return True
    if HQ_START_HOUR < HQ_END_HOUR:
        return HQ_START_HOUR <= now.hour < HQ_END_HOUR
    return now.hour >= HQ_START_HOUR or now.hour < HQ_END_HOUR


def next_hq_window_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(TIMEZONE)
    start = now.replace(hour=HQ_START_HOUR, minute=0, second=0, microsecond=0)
    end = now.replace(hour=HQ_END_HOUR, minute=0, second=0, microsecond=0)
    if HQ_END_HOUR <= HQ_START_HOUR:
        # Overnight window, e.g. 22:00 -> 07:00.
        if now.hour < HQ_END_HOUR:
            start -= timedelta(days=1)
        elif now.hour >= HQ_START_HOUR:
            return now
        else:
            return start
    else:
        if start <= now < end:
            return now
    if now >= start:
        start += timedelta(days=1)
    return start


def parse_not_before(value: str | None) -> float:
    if not value:
        return next_hq_window_start().timestamp()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, "hq_not_before must be an ISO-8601 datetime") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TIMEZONE)
    return dt.timestamp()


def create_job(
    source_name: str,
    fast_model: str,
    fast_device: str | None,
    two_stems: str | None,
    hq_enabled: bool,
    hq_model: str | None,
    hq_device: str | None,
    hq_not_before: str | None,
    callback_url: str | None,
    callback_secret: str | None,
    separate: bool = True,
) -> str:
    if not separate:
        # Analysis only (issue #7): nothing to separate, so no HQ pass and no model to check.
        if not analysis.ANALYSIS_ENABLED:
            raise HTTPException(400, "Analysis is turned off on this server: an analysis-only job can't run")
        if hq_enabled:
            raise HTTPException(400, "An analysis-only job has no HQ pass")
        two_stems = None
    validate_two_stems(two_stems)
    selected_fast_device = validate_model_device(fast_model, fast_device)
    selected_hq_model = hq_model or HQ_DEFAULT_MODEL
    selected_hq_device = validate_model_device(selected_hq_model, hq_device or selected_fast_device) if hq_enabled else None
    hq_ts = parse_not_before(hq_not_before) if hq_enabled else None
    jid = str(uuid.uuid4())
    now = time.time()
    (JOBS_DIR / jid / "input").mkdir(parents=True)
    result_dir(jid, "fast").mkdir(parents=True)
    result_dir(jid, "hq").mkdir(parents=True)
    with db() as conn:
        conn.execute("""
            INSERT INTO jobs(
                id,status,model,device,two_stems,source_name,created_at,updated_at,
                fast_model,fast_device,fast_status,
                hq_enabled,hq_model,hq_device,hq_status,hq_not_before,
                callback_url,callback_secret,separate
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            jid, "queued", fast_model, selected_fast_device, two_stems, source_name, now, now,
            fast_model, selected_fast_device, "queued",
            1 if hq_enabled else 0, selected_hq_model if hq_enabled else None,
            selected_hq_device, "scheduled" if hq_enabled else "disabled", hq_ts,
            callback_url, callback_secret, 1 if separate else 0,
        ))
    return jid


async def save_upload(upload: UploadFile, dest: Path, limit: int = MAX_UPLOAD) -> None:
    total = 0
    with dest.open("wb") as out:
        while chunk := await upload.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, "Upload too large")
            out.write(chunk)


def _ip_is_private(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified)


def _host_is_private(hostname: str) -> bool:
    try:
        addresses = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False
    for item in addresses:
        try:
            ip = ipaddress.ip_address(item[4][0])
        except ValueError:
            continue
        if _ip_is_private(ip):
            return True
    return False


def validate_remote_url(url: str, allow_private: bool, purpose: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(400, f"Only http/https {purpose} URLs are supported")
    if not allow_private and _host_is_private(parsed.hostname):
        raise HTTPException(400, f"Private-network {purpose} URLs are disabled")


# Tests swap in an httpx.MockTransport; None is httpx's own.
_OUTSIDE_TRANSPORT: httpx.AsyncBaseTransport | None = None
MAX_REDIRECTS = 5


def _checked_address(hostname: str, port: int, purpose: str) -> str:
    """Resolve a host and return one of its addresses, refusing it if any is private.

    Connecting to the address checked here (not resolving again) is what stops a
    name from pointing elsewhere between the check and the connection.
    """
    try:
        literal = ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise HTTPException(400, f"The {purpose} host could not be resolved") from exc
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
        if not addresses:
            raise HTTPException(400, f"The {purpose} host could not be resolved")
    if any(_ip_is_private(ip) for ip in addresses):
        raise HTTPException(400, f"Private-network {purpose} URLs are disabled")
    # IPv4 first: hosts without IPv6 routing still connect.
    return str(sorted(addresses, key=lambda ip: ip.version)[0])


def _proxied(parsed) -> bool:
    """Whether httpx will send this URL through a proxy from the environment."""
    import urllib.request
    proxies = urllib.request.getproxies()
    return bool(proxies.get(parsed.scheme) or proxies.get("all")) and not urllib.request.proxy_bypass(parsed.hostname)


def _outside_request(client: httpx.AsyncClient, method: str, url: str, allow_private: bool,
                     purpose: str, **kwargs) -> httpx.Request:
    """A request to an outside address, pinned to a checked IP unless private ones are allowed."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(400, f"Only http/https {purpose} URLs are supported")
    if allow_private:
        return client.build_request(method, url, **kwargs)
    if _proxied(parsed):
        # The proxy resolves and connects; check the name, as before, and leave the rest to it.
        validate_remote_url(url, False, purpose)
        return client.build_request(method, url, **kwargs)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    ip = _checked_address(parsed.hostname, port, purpose)
    host = f"[{ip}]" if ":" in ip else ip
    userinfo = parsed.netloc.rsplit("@", 1)[0] + "@" if "@" in parsed.netloc else ""
    pinned = urlunparse(parsed._replace(netloc=f"{userinfo}{host}:{port}"))
    headers = dict(kwargs.pop("headers", None) or {})
    headers["Host"] = parsed.netloc.rsplit("@", 1)[-1]
    extensions = {"sni_hostname": parsed.hostname} if parsed.scheme == "https" else {}
    return client.build_request(method, pinned, headers=headers, extensions=extensions, **kwargs)


async def download_url(url: str, dest: Path) -> None:
    """Download a source, checking every redirect's address as well as the first (issue #14)."""
    validate_remote_url(url, ALLOW_PRIVATE_SOURCE_URLS, "source")
    total = 0
    timeout = httpx.Timeout(30.0, read=600.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=_OUTSIDE_TRANSPORT) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            request = _outside_request(client, "GET", current, ALLOW_PRIVATE_SOURCE_URLS, "source")
            response = await client.send(request, stream=True)
            try:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise HTTPException(502, "Source redirect without a location")
                    current = urljoin(current, location)
                    continue
                response.raise_for_status()
                with dest.open("wb") as out:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        total += len(chunk)
                        if total > MAX_UPLOAD:
                            out.close()
                            dest.unlink(missing_ok=True)
                            raise HTTPException(413, "Remote file too large")
                        out.write(chunk)
                return
            finally:
                await response.aclose()
        raise HTTPException(400, "Too many source redirects")


def upload_r2(job_id: str, quality: str, files: list[Path]) -> dict | None:
    if os.getenv("DEMUX_R2_ENABLED", "false").lower() != "true":
        return None
    required = ["DEMUX_R2_ENDPOINT", "DEMUX_R2_ACCESS_KEY_ID", "DEMUX_R2_SECRET_ACCESS_KEY", "DEMUX_R2_BUCKET"]
    if not all(os.getenv(k) for k in required):
        raise RuntimeError("R2 is enabled but its configuration is incomplete")
    prefix = os.getenv("DEMUX_R2_PREFIX", "demucs").strip("/")
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["DEMUX_R2_ENDPOINT"],
        aws_access_key_id=os.environ["DEMUX_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["DEMUX_R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )
    bucket = os.environ["DEMUX_R2_BUCKET"]
    objects = {}
    for path in files:
        key = f"{prefix}/{job_id}/{quality}/{path.name}"
        client.upload_file(str(path), bucket, key)
        objects[path.stem] = {"bucket": bucket, "key": key}
    return objects


def run_demucs(job_id: str, quality: Literal["fast", "hq"]) -> None:
    row = get_job(job_id)
    job = JOBS_DIR / job_id
    inputs = list((job / "input").iterdir())
    if not inputs:
        raise RuntimeError("Input file missing")
    src = inputs[0]
    temp_out = job / f"demucs-out-{quality}"
    log_path = job / f"demucs-{quality}.log"
    model = row[f"{quality}_model"]
    device = row[f"{quality}_device"]
    cmd = [
        DEMUCS_BIN,
        "-d", device,
        "-n", model,
        "-o", str(temp_out),
    ]
    if device == "cpu":
        cmd += ["-j", str(CPU_JOBS)]
    if row["two_stems"]:
        cmd += ["--two-stems", row["two_stems"]]
    cmd.append(str(src))

    with log_path.open("w") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Demucs {quality} stage failed (exit {proc.returncode}); see {log_path.name}")

    candidates = list(temp_out.rglob("*.wav")) + list(temp_out.rglob("*.flac")) + list(temp_out.rglob("*.mp3"))
    if not candidates:
        raise RuntimeError("Demucs produced no output files")
    out = result_dir(job_id, quality)
    for p in candidates:
        shutil.copy2(p, out / p.name)
    shutil.rmtree(temp_out, ignore_errors=True)


def webhook_payload(job_id: str, event: str) -> dict:
    row = get_job(job_id)
    return {
        "event": event,
        "job_id": job_id,
        "timestamp": datetime.now(TIMEZONE).isoformat(),
        "job": public_job(row),
    }


def enqueue_notification(job_id: str, event: str) -> None:
    row = get_job(job_id)
    if row["callback_url"]:
        store_notification(row, event, webhook_payload(job_id, event))


def store_notification(row: sqlite3.Row, event: str, payload: dict) -> None:
    now = time.time()
    with db() as conn:
        conn.execute("""
            INSERT INTO notifications(job_id,event,url,secret,payload_json,status,attempts,next_attempt,created_at)
            VALUES(?,?,?,?,?,'pending',0,?,?)
        """, (
            row["id"], event, row["callback_url"], row["callback_secret"],
            json.dumps(payload, separators=(",", ":")), now, now,
        ))


def validate_lyrics(lyrics: str | None) -> None:
    if lyrics is not None and len(lyrics.encode("utf-8")) > analysis.MAX_LYRICS_BYTES:
        raise HTTPException(400, f"lyrics must be at most {analysis.MAX_LYRICS_BYTES // 1024} KB")


def save_lyrics(job_id: str, lyrics: str | None) -> None:
    """Kept beside the job's input until its analysis has read them (issue #22), then removed."""
    if lyrics and lyrics.strip():
        (JOBS_DIR / job_id / "lyrics.txt").write_text(lyrics, encoding="utf-8")


def parse_hints(hints: Any) -> dict | None:
    """A job's `hints` (issue #25): an object, or its JSON in a form field. 400 when unreadable."""
    if hints is None or hints == "":
        return None
    if isinstance(hints, str):
        try:
            hints = json.loads(hints)
        except ValueError:
            raise HTTPException(400, "hints must be a JSON object")
    try:
        analysis.read_hints(hints)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return hints or None


def save_hints(job_id: str, hints: dict | None) -> None:
    if hints:
        (JOBS_DIR / job_id / "hints.json").write_text(json.dumps(hints), encoding="utf-8")


def run_analysis(job_id: str) -> dict | None:
    """The job's analysis, in a child process stopped at ANALYSIS_HARD_LIMIT_SECONDS (issue #7)."""
    lyrics_path = JOBS_DIR / job_id / "lyrics.txt"
    hints_path = JOBS_DIR / job_id / "hints.json"
    try:
        row = get_job(job_id)
        inputs = sorted((JOBS_DIR / job_id / "input").iterdir())
        lyrics = lyrics_path.read_text(encoding="utf-8") if lyrics_path.exists() else None
        hints = json.loads(hints_path.read_text(encoding="utf-8")) if hints_path.exists() else None
        return analysis.analyze_job_with_limit(
            result_files(job_id, "fast"), inputs[0] if inputs else None,
            JOBS_DIR / job_id, row["fast_device"], lyrics, hints,
        )
    except Exception:
        analysis.log.exception("analysis failed for job %s", job_id)
        return None
    finally:
        lyrics_path.unlink(missing_ok=True)


def process_stage(job_id: str, quality: Literal["fast", "hq"]) -> None:
    now = time.time()
    overall_processing = "fast_processing" if quality == "fast" else "hq_processing"
    with db() as conn:
        conn.execute(
            f"UPDATE jobs SET status=?,{quality}_status='processing',updated_at=?,error=NULL WHERE id=?",
            (overall_processing, now, job_id),
        )
    if quality == "hq":
        enqueue_notification(job_id, "hq.started")
    try:
        separating = quality == "hq" or bool(get_job(job_id)["separate"])
        r2 = None
        if separating:
            run_demucs(job_id, quality)
            r2 = upload_r2(job_id, quality, result_files(job_id, quality))
        found = None
        if quality == "fast":
            # Last step of the fast pass: the analysis must be stored before the stage is
            # reported completed. It never fails the job.
            found = run_analysis(job_id)
        finished = time.time()
        if quality == "fast":
            row = get_job(job_id)
            overall = "hq_scheduled" if row["hq_enabled"] else "completed"
            with db() as conn:
                conn.execute("""
                    UPDATE jobs SET status=?,fast_status='completed',fast_completed_at=?,fast_r2_json=?,
                        analysis_json=?,updated_at=?
                    WHERE id=?
                """, (overall, finished, json.dumps(r2) if r2 else None,
                      json.dumps(found) if found else None, finished, job_id))
            enqueue_notification(job_id, "fast.completed")
        else:
            with db() as conn:
                conn.execute("""
                    UPDATE jobs SET status='completed',hq_status='completed',hq_completed_at=?,hq_r2_json=?,updated_at=?
                    WHERE id=?
                """, (finished, json.dumps(r2) if r2 else None, finished, job_id))
            enqueue_notification(job_id, "hq.completed")
    except Exception as exc:
        error = str(exc)[:4000]
        with db() as conn:
            if quality == "fast":
                conn.execute(
                    "UPDATE jobs SET status='failed',fast_status='failed',updated_at=?,error=? WHERE id=?",
                    (time.time(), error, job_id),
                )
            else:
                # Keep fast output usable even if the HQ upgrade fails.
                conn.execute(
                    "UPDATE jobs SET status='fast_completed',hq_status='failed',updated_at=?,error=? WHERE id=?",
                    (time.time(), error, job_id),
                )
        enqueue_notification(job_id, f"{quality}.failed")


def get_score(score_id: str) -> sqlite3.Row:
    with db() as conn:
        row = conn.execute("SELECT * FROM scores WHERE id=?", (score_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Score not found")
    return row


SCORE_FILES = {"score.musicxml": "application/vnd.recordare.musicxml+xml", "review.json": "application/json"}


def public_score(row: sqlite3.Row) -> dict:
    done = row["status"] == "completed"
    return {
        "id": row["id"],
        "status": row["status"],
        "source_name": row["source_name"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
        "error": row["error"],
        "converter": json.loads(row["converter_json"]) if row["converter_json"] else None,
        "files": [
            {"name": name, "download_url": public_url(f"/api/v1/scores/{row['id']}/files/{name}")}
            for name in SCORE_FILES
        ] if done else [],
        "callback_configured": bool(row["callback_url"]),
    }


def process_score(score_id: str) -> None:
    with db() as conn:
        conn.execute("UPDATE scores SET status='processing',updated_at=? WHERE id=?", (time.time(), score_id))
    folder = SCORES_DIR / score_id
    try:
        words = folder / "song.cho"
        found = scores.convert(
            (folder / "score.pdf").read_bytes(), get_score(score_id)["source_name"],
            words.read_text(encoding="utf-8") if words.exists() else None,
        )
        (folder / "score.musicxml").write_text(found["musicxml"], encoding="utf-8")
        (folder / "review.json").write_text(json.dumps(found["review"], ensure_ascii=False), encoding="utf-8")
        result = ("completed", time.time(), None, json.dumps(found["converter"]))
    except scores.NotConverted as exc:
        result = ("failed", None, str(exc)[:4000], None)
    except Exception as exc:
        analysis.log.exception("score %s failed", score_id)
        result = ("failed", None, str(exc)[:4000], None)
    with db() as conn:
        conn.execute(
            "UPDATE scores SET status=?,completed_at=?,error=?,converter_json=?,updated_at=? WHERE id=?",
            (*result, time.time(), score_id),
        )
    row = get_score(score_id)
    if row["callback_url"]:
        event = f"score.{row['status']}"
        store_notification(row, event, {
            "event": event,
            "score_id": score_id,
            "timestamp": datetime.now(TIMEZONE).isoformat(),
            "score": public_score(row),
        })


async def enqueue_score(score_id: str) -> None:
    """In the audio jobs' queue, so the two never compete for the processor; before HQ passes, like an analysis."""
    async with queue_lock:
        if (score_id, "score") not in queued_work:
            queued_work.add((score_id, "score"))
            await work_queue.put((5, time.time(), score_id, "score"))


async def enqueue_work(job_id: str, quality: Literal["fast", "hq"]) -> None:
    key = (job_id, quality)
    async with queue_lock:
        if key in queued_work:
            return
        queued_work.add(key)
        priority = 0 if quality == "fast" else 10
        if quality == "fast" and not get_job(job_id)["separate"]:
            priority = 5  # analysis only: after the separations waiting, before HQ passes
        await work_queue.put((priority, time.time(), job_id, quality))


async def worker() -> None:
    while True:
        _, _, job_id, quality = await work_queue.get()
        async with queue_lock:
            queued_work.discard((job_id, quality))
        try:
            if quality == "score":
                if get_score(job_id)["status"] == "queued":
                    await asyncio.to_thread(process_score, job_id)
                continue
            row = get_job(job_id)
            expected = row[f"{quality}_status"]
            if expected in {"queued", "scheduled"}:
                if quality == "hq" and not hq_window_open():
                    continue
                await asyncio.to_thread(process_stage, job_id, quality)
        except HTTPException:
            pass
        finally:
            work_queue.task_done()


async def scheduler_loop() -> None:
    while True:
        now = time.time()
        with db() as conn:
            fast_rows = conn.execute(
                "SELECT id FROM jobs WHERE fast_status='queued' ORDER BY created_at"
            ).fetchall()
            score_rows = conn.execute("SELECT id FROM scores WHERE status='queued' ORDER BY created_at").fetchall()
            hq_rows = []
            if hq_window_open():
                hq_rows = conn.execute("""
                    SELECT id FROM jobs
                    WHERE hq_enabled=1 AND hq_status='scheduled' AND fast_status='completed'
                      AND hq_not_before IS NOT NULL AND hq_not_before <= ?
                    ORDER BY hq_not_before, created_at
                    LIMIT 1
                """, (now,)).fetchall()
        for row in fast_rows:
            await enqueue_work(row["id"], "fast")
        for row in score_rows:
            await enqueue_score(row["id"])
        for row in hq_rows:
            await enqueue_work(row["id"], "hq")
        await asyncio.sleep(10)


def _retry_delay(attempt: int) -> int:
    schedule = [30, 120, 600, 3600, 3600]
    return schedule[min(max(attempt - 1, 0), len(schedule) - 1)]


async def webhook_loop() -> None:
    while True:
        now = time.time()
        with db() as conn:
            row = conn.execute("""
                SELECT * FROM notifications
                WHERE status='pending' AND next_attempt <= ?
                ORDER BY id LIMIT 1
            """, (now,)).fetchone()
        if not row:
            await asyncio.sleep(5)
            continue

        attempts = row["attempts"] + 1
        try:
            validate_remote_url(row["url"], ALLOW_PRIVATE_CALLBACK_URLS, "callback")
            body = row["payload_json"].encode()
            headers = {"Content-Type": "application/json", "User-Agent": "demucs-api-webhook/1"}
            if row["secret"]:
                signature = hmac.new(row["secret"].encode(), body, hashlib.sha256).hexdigest()
                headers["X-Demucs-Signature"] = f"sha256={signature}"
            async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT, follow_redirects=False,
                                         transport=_OUTSIDE_TRANSPORT) as client:
                request = _outside_request(client, "POST", row["url"], ALLOW_PRIVATE_CALLBACK_URLS,
                                           "callback", content=body, headers=headers)
                response = await client.send(request)
                response.raise_for_status()
            with db() as conn:
                conn.execute(
                    "UPDATE notifications SET status='delivered',attempts=?,delivered_at=?,last_error=NULL WHERE id=?",
                    (attempts, time.time(), row["id"]),
                )
        except Exception as exc:
            status = "failed" if attempts >= WEBHOOK_MAX_ATTEMPTS else "pending"
            next_attempt = time.time() + _retry_delay(attempts)
            with db() as conn:
                conn.execute("""
                    UPDATE notifications SET status=?,attempts=?,next_attempt=?,last_error=? WHERE id=?
                """, (status, attempts, next_attempt, str(exc)[:2000], row["id"]))


async def cleanup_loop() -> None:
    while True:
        await asyncio.sleep(3600)
        cutoff = time.time() - TTL_HOURS * 3600
        with db() as conn:
            rows = conn.execute("""
                SELECT id FROM jobs
                WHERE status IN ('completed','failed','fast_completed') AND updated_at < ?
            """, (cutoff,)).fetchall()
            for row in rows:
                shutil.rmtree(JOBS_DIR / row["id"], ignore_errors=True)
                conn.execute("DELETE FROM notifications WHERE job_id=?", (row["id"],))
                conn.execute("DELETE FROM jobs WHERE id=?", (row["id"],))
            old_scores = conn.execute(
                "SELECT id FROM scores WHERE status IN ('completed','failed') AND updated_at < ?", (cutoff,)
            ).fetchall()
        for row in old_scores:
            remove_score(row["id"])


def remove_score(score_id: str) -> None:
    shutil.rmtree(SCORES_DIR / score_id, ignore_errors=True)
    with db() as conn:
        conn.execute("DELETE FROM notifications WHERE job_id=?", (score_id,))
        conn.execute("DELETE FROM scores WHERE id=?", (score_id,))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    tasks = [
        asyncio.create_task(worker()),
        asyncio.create_task(scheduler_loop()),
        asyncio.create_task(webhook_loop()),
        asyncio.create_task(cleanup_loop()),
    ]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Songverse Sonic", version="1.12.0", lifespan=lifespan)


class StageRequest(BaseModel):
    model: str = DEFAULT_MODEL
    device: str | None = None


class HqRequest(BaseModel):
    enabled: bool = True
    model: str = HQ_DEFAULT_MODEL
    device: str | None = None
    not_before: datetime | None = None


class UrlJob(BaseModel):
    source_url: HttpUrl
    separate: bool = True
    fast: StageRequest = StageRequest()
    hq: HqRequest | None = None
    two_stems: str | None = None
    callback_url: HttpUrl | None = None
    callback_secret: str | None = None
    lyrics: str | None = None
    hints: dict | None = None


class HqScheduleRequest(BaseModel):
    model: str = HQ_DEFAULT_MODEL
    device: str | None = None
    not_before: datetime | None = None


def analysis_info() -> dict:
    return {
        "enabled": analysis.ANALYSIS_ENABLED,
        "backend": analysis.ANALYSIS_BACKEND if analysis.ANALYSIS_ENABLED else None,
        # Since 1.7: the chord engine, or null when chords are off (issue #15).
        "chords": analysis.ANALYSIS_CHORDS if analysis.ANALYSIS_ENABLED and analysis.ANALYSIS_CHORDS != "off" else None,
        # Since 1.8 (issue #7): what it can find, and whether it takes analysis-only jobs.
        "parts": ([] if not analysis.ANALYSIS_ENABLED else
                  ["rhythm", "key", "sections"] + (["chords"] if analysis.ANALYSIS_CHORDS != "off" else [])),
        "analysis_only": analysis.ANALYSIS_ENABLED,
        # Since 1.9 (issue #22): a job's `lyrics` are read, to find the client's own sections.
        "lyrics": analysis.ANALYSIS_ENABLED,
        # Since 1.11 (issue #25): what was nearly picked comes with the analysis, and a job's `hints`
        # (what the user says) are kept as given.
        "alternatives": analysis.ANALYSIS_ENABLED,
        "hints": analysis.ANALYSIS_ENABLED,
    }


@app.get("/api/v1/health")
def health():
    with db() as conn:
        queued_fast = conn.execute("SELECT COUNT(*) FROM jobs WHERE fast_status='queued'").fetchone()[0]
        scheduled_hq = conn.execute("SELECT COUNT(*) FROM jobs WHERE hq_status='scheduled'").fetchone()[0]
    return {
        "status": "ok",
        "service": "songverse-sonic",
        "version": VERSION,
        "queue_depth": work_queue.qsize(),
        "queued_fast": queued_fast,
        "scheduled_hq": scheduled_hq,
        "default_model": DEFAULT_MODEL,
        "hq_default_model": HQ_DEFAULT_MODEL,
        "default_device": DEFAULT_DEVICE,
        "allowed_devices": sorted(ALLOWED_DEVICES),
        "timezone": str(TIMEZONE),
        "hq_window": {"start_hour": HQ_START_HOUR, "end_hour": HQ_END_HOUR},
        "analysis": analysis_info(),
        "scores": scores.info(),
    }


@app.get("/api/v1/models", dependencies=[Depends(auth)])
def models():
    return {
        "models": sorted(ALLOWED_MODELS),
        "default": DEFAULT_MODEL,
        "hq_default": HQ_DEFAULT_MODEL,
        "devices": sorted(ALLOWED_DEVICES),
        "default_device": DEFAULT_DEVICE,
        "analysis": analysis_info(),
        "scores": scores.info(),
    }


@app.get("/api/v1/queue", dependencies=[Depends(auth)])
def queue_status():
    with db() as conn:
        rows = conn.execute("""
            SELECT id,status,source_name,fast_status,hq_status,hq_not_before,created_at
            FROM jobs
            WHERE fast_status IN ('queued','processing') OR hq_status IN ('scheduled','processing')
            ORDER BY created_at
        """).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.post("/api/v1/jobs", dependencies=[Depends(auth)], status_code=202)
async def upload_job(
    file: UploadFile = File(...),
    model: str = Form(DEFAULT_MODEL),
    device: str | None = Form(None),
    two_stems: str | None = Form(None),
    hq_enabled: bool = Form(False),
    hq_model: str = Form(HQ_DEFAULT_MODEL),
    hq_device: str | None = Form(None),
    hq_not_before: str | None = Form(None),
    callback_url: str | None = Form(None),
    callback_secret: str | None = Form(None),
    separate: bool = Form(True),
    lyrics: str | None = Form(None),
    hints: str | None = Form(None),
):
    if callback_url:
        validate_remote_url(callback_url, ALLOW_PRIVATE_CALLBACK_URLS, "callback")
    validate_lyrics(lyrics)
    hint_values = parse_hints(hints)
    jid = create_job(
        file.filename or "upload", model, device, two_stems,
        hq_enabled, hq_model, hq_device, hq_not_before,
        callback_url, callback_secret, separate,
    )
    save_lyrics(jid, lyrics)
    save_hints(jid, hint_values)
    dest = JOBS_DIR / jid / "input" / Path(file.filename or "input.bin").name
    try:
        await save_upload(file, dest)
    except Exception:
        shutil.rmtree(JOBS_DIR / jid, ignore_errors=True)
        with db() as conn:
            conn.execute("DELETE FROM jobs WHERE id=?", (jid,))
        raise
    await enqueue_work(jid, "fast")
    return public_job(get_job(jid))


@app.post("/api/v1/jobs/url", dependencies=[Depends(auth)], status_code=202)
async def url_job(payload: UrlJob):
    source = str(payload.source_url)
    validate_remote_url(source, ALLOW_PRIVATE_SOURCE_URLS, "source")
    callback = str(payload.callback_url) if payload.callback_url else None
    if callback:
        validate_remote_url(callback, ALLOW_PRIVATE_CALLBACK_URLS, "callback")
    validate_lyrics(payload.lyrics)
    hint_values = parse_hints(payload.hints)
    hq = payload.hq
    name = Path(urlparse(source).path).name or "remote-audio"
    jid = create_job(
        name,
        payload.fast.model,
        payload.fast.device,
        payload.two_stems,
        bool(hq and hq.enabled),
        hq.model if hq else None,
        hq.device if hq else None,
        hq.not_before.isoformat() if hq and hq.not_before else None,
        callback,
        payload.callback_secret,
        payload.separate,
    )
    save_lyrics(jid, payload.lyrics)
    save_hints(jid, hint_values)
    dest = JOBS_DIR / jid / "input" / Path(name).name
    try:
        await download_url(source, dest)
    except Exception:
        shutil.rmtree(JOBS_DIR / jid, ignore_errors=True)
        with db() as conn:
            conn.execute("DELETE FROM jobs WHERE id=?", (jid,))
        raise
    await enqueue_work(jid, "fast")
    return public_job(get_job(jid))


@app.get("/api/v1/jobs/{job_id}", dependencies=[Depends(auth)])
def job_status(job_id: str):
    return public_job(get_job(job_id))


@app.post("/api/v1/jobs/{job_id}/hq", dependencies=[Depends(auth)], status_code=202)
async def schedule_hq(job_id: str, payload: HqScheduleRequest):
    row = get_job(job_id)
    if row["hq_status"] == "processing":
        raise HTTPException(409, "HQ processing is already running")
    device = validate_model_device(payload.model, payload.device or row["fast_device"])
    not_before = payload.not_before.timestamp() if payload.not_before else next_hq_window_start().timestamp()
    with db() as conn:
        conn.execute("""
            UPDATE jobs SET hq_enabled=1,hq_model=?,hq_device=?,hq_status='scheduled',hq_not_before=?,
                hq_completed_at=NULL,hq_r2_json=NULL,updated_at=?,status=CASE WHEN fast_status='completed' THEN 'hq_scheduled' ELSE status END
            WHERE id=?
        """, (payload.model, device, not_before, time.time(), job_id))
    return public_job(get_job(job_id))


@app.delete("/api/v1/jobs/{job_id}/hq", dependencies=[Depends(auth)])
def cancel_hq(job_id: str):
    row = get_job(job_id)
    if row["hq_status"] == "processing":
        raise HTTPException(409, "Cannot cancel HQ while it is processing")
    with db() as conn:
        conn.execute("""
            UPDATE jobs SET hq_enabled=0,hq_status='cancelled',updated_at=?,
                status=CASE WHEN fast_status='completed' THEN 'completed' ELSE status END
            WHERE id=?
        """, (time.time(), job_id))
    return public_job(get_job(job_id))


@app.get("/api/v1/jobs/{job_id}/log", dependencies=[Depends(auth)], response_class=PlainTextResponse)
def job_log_legacy(job_id: str):
    return job_log(job_id, "fast")


@app.get("/api/v1/jobs/{job_id}/log/{quality}", dependencies=[Depends(auth)], response_class=PlainTextResponse)
def job_log(job_id: str, quality: Literal["fast", "hq"]):
    get_job(job_id)
    path = JOBS_DIR / job_id / f"demucs-{quality}.log"
    if not path.exists():
        return ""
    return path.read_text(errors="replace")[-100_000:]


@app.get("/api/v1/jobs/{job_id}/files/{quality}/{filename}", dependencies=[Depends(auth)])
def job_file(job_id: str, quality: Literal["fast", "hq"], filename: str):
    get_job(job_id)
    safe = Path(filename).name
    path = result_dir(job_id, quality) / safe
    if not path.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=safe)


@app.get("/api/v1/jobs/{job_id}/notifications", dependencies=[Depends(auth)])
def notifications(job_id: str):
    get_job(job_id)
    with db() as conn:
        rows = conn.execute("""
            SELECT id,event,status,attempts,next_attempt,last_error,created_at,delivered_at
            FROM notifications WHERE job_id=? ORDER BY id
        """, (job_id,)).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.delete("/api/v1/jobs/{job_id}", dependencies=[Depends(auth)])
def delete_job(job_id: str):
    row = get_job(job_id)
    if row["fast_status"] == "processing" or row["hq_status"] == "processing":
        raise HTTPException(409, "Cannot delete a processing job")
    shutil.rmtree(JOBS_DIR / job_id, ignore_errors=True)
    with db() as conn:
        conn.execute("DELETE FROM notifications WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
    return {"id": job_id, "deleted": True}


@app.post("/api/v1/scores", dependencies=[Depends(auth)], status_code=202)
async def upload_score(
    file: UploadFile = File(...),
    chordpro: str | None = Form(None),
    callback_url: str | None = Form(None),
    callback_secret: str | None = Form(None),
):
    if not scores.URL:
        raise HTTPException(400, "Sheet music isn't converted on this server: set DEMUX_SCORES_URL")
    if callback_url:
        validate_remote_url(callback_url, ALLOW_PRIVATE_CALLBACK_URLS, "callback")
    if chordpro and len(chordpro.encode("utf-8")) > scores.MAX_CHORDPRO_BYTES:
        raise HTTPException(400, f"chordpro must be at most {scores.MAX_CHORDPRO_BYTES // 1024} KB")
    sid = str(uuid.uuid4())
    folder = SCORES_DIR / sid
    folder.mkdir(parents=True)
    try:
        await save_upload(file, folder / "score.pdf", scores.MAX_UPLOAD)
        with (folder / "score.pdf").open("rb") as pdf:
            if b"%PDF-" not in pdf.read(1024):
                raise HTTPException(400, "This file isn't a PDF")
        if chordpro and chordpro.strip():
            (folder / "song.cho").write_text(chordpro, encoding="utf-8")
        now = time.time()
        with db() as conn:
            conn.execute("""
                INSERT INTO scores(id,status,source_name,created_at,updated_at,callback_url,callback_secret)
                VALUES(?,'queued',?,?,?,?,?)
            """, (sid, Path(file.filename or "score.pdf").stem, now, now, callback_url, callback_secret))
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    await enqueue_score(sid)
    return public_score(get_score(sid))


@app.get("/api/v1/scores/{score_id}", dependencies=[Depends(auth)])
def score_status(score_id: str):
    return public_score(get_score(score_id))


@app.get("/api/v1/scores/{score_id}/files/{filename}", dependencies=[Depends(auth)])
def score_file(score_id: str, filename: str):
    row = get_score(score_id)
    path = SCORES_DIR / row["id"] / filename
    if filename not in SCORE_FILES or row["status"] != "completed" or not path.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=filename, media_type=SCORE_FILES[filename])


@app.delete("/api/v1/scores/{score_id}", dependencies=[Depends(auth)])
def delete_score(score_id: str):
    if get_score(score_id)["status"] == "processing":
        raise HTTPException(409, "Cannot delete a score while it is converted")
    remove_score(score_id)
    return {"id": score_id, "deleted": True}
