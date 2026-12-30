"""The converter as a small service for Songverse Sonic: GET /health, POST /convert. One PDF at a time, each in a process
of its own that is stopped at SCORES_TIMEOUT_SECONDS. It keeps nothing, and is meant for Sonic alone: never publish its port."""

import asyncio
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile

from convert import NAME, VERSION

HERE = Path(__file__).resolve().parent
KEY = os.getenv("SCORES_KEY", "").strip()
TIMEOUT = float(os.getenv("SCORES_TIMEOUT_SECONDS", "900"))
MAX_BYTES = int(os.getenv("SCORES_MAX_UPLOAD_MB", "50")) * 1024 * 1024
MAX_CHORDPRO_BYTES = 256 * 1024

app = FastAPI(title="Songverse Sonic: sheet music converter", version=str(VERSION))
one_at_a_time = asyncio.Lock()


def auth(x_api_key: str | None = Header(None)) -> None:
    if KEY and not secrets.compare_digest((x_api_key or "").encode(), KEY.encode()):
        raise HTTPException(401, "Invalid API key")


@app.get("/health")
def health():
    return {"status": "ok", "converter": {"name": NAME, "version": VERSION}}


async def run(*args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(HERE / "convert.py"), *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, said = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(422, f"Stopped: this PDF took more than {TIMEOUT:.0f} seconds") from None
    finally:
        # Also when Sonic hangs up: nothing goes on reading a PDF no one waits for.
        if process.returncode is None:
            process.kill()
            await process.wait()
    return process.returncode, said.decode("utf8", "replace")


@app.post("/convert", dependencies=[Depends(auth)])
async def convert(file: UploadFile = File(...), chordpro: str | None = Form(None), name: str | None = Form(None)):
    pdf = await file.read(MAX_BYTES + 1)
    if len(pdf) > MAX_BYTES:
        raise HTTPException(413, f"The PDF is larger than {MAX_BYTES // 1024 // 1024} MB")
    if chordpro and len(chordpro.encode()) > MAX_CHORDPRO_BYTES:
        raise HTTPException(400, f"The ChordPro file is larger than {MAX_CHORDPRO_BYTES // 1024} KB")
    async with one_at_a_time:
        with tempfile.TemporaryDirectory() as folder:
            source, out = Path(folder) / "score.pdf", Path(folder) / "out"
            source.write_bytes(pdf)
            args = [str(source), str(out), f"--name={name or Path(file.filename or 'score').stem}"]
            if chordpro and chordpro.strip():
                words = Path(folder) / "song.cho"
                words.write_text(chordpro, encoding="utf8")
                args.append(f"--chordpro={words}")
            code, said = await run(*args)
            if code == 3:
                raise HTTPException(422, said.strip())
            if code:
                print(said, file=sys.stderr, flush=True)
                raise HTTPException(500, "The converter failed: " + (said.strip().splitlines() or ["no message"])[-1][:500])
            return {
                "converter": {"name": NAME, "version": VERSION},
                "musicxml": (out / "score.musicxml").read_text(encoding="utf8"),
                "review": json.loads((out / "review.json").read_text(encoding="utf8")),
            }
