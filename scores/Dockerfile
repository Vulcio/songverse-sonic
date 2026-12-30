# The sheet music converter that Songverse Sonic can call (AGPL-3.0, see README.md here). CPU only.
#   docker build -t songverse-sonic-scores scores
ARG BASE=python:3.12-slim-bookworm
FROM ${BASE}

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl libgomp1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/scores
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY LICENSE README.md convert.py server.py ./
COPY lib/ ./lib/
# homr's and RapidOCR's models are kept in their packages: downloaded now, by reading a sheet, so the
# image needs no network and nothing to write to. It also proves that this image converts.
COPY tests/one-voice.pdf /tmp/
RUN python convert.py /tmp/one-voice.pdf /tmp/out && rm -rf /tmp/out /tmp/one-voice.pdf \
 && useradd --system --uid 10002 --no-create-home --shell /usr/sbin/nologin scores

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
USER scores
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD curl -fsS http://127.0.0.1:8001/health >/dev/null || exit 1
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001", "--no-proxy-headers"]
