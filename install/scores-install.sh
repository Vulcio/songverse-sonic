#!/usr/bin/env bash
# Installs or updates the sheet music converter (scores/, AGPL-3.0) in Sonic's own LXC: a program of its own, with its
# folder, Python environment, account and service, that only this LXC can reach. Run by demucs-api-install.sh and `update`,
# before they (re)start Sonic. Sonic's files are left alone, but for the two settings that tell it where the converter is.
set -Eeuo pipefail

REPO="${DEMUX_API_REPO:?DEMUX_API_REPO is required}"
BRANCH="${DEMUX_API_BRANCH:-main}"
ARCHIVE_URL="${DEMUX_API_ARCHIVE_URL:-https://github.com/${REPO}/archive/${BRANCH}.tar.gz}"
CONF_DIR="/etc/demucs-api"
SONIC_ENV="$CONF_DIR/demucs-api.env"
SCORES_ENV="$CONF_DIR/scores.env"
SCORES_DIR="/opt/songverse-scores"
SCORES_USER="songverse-scores"
SCORES_PORT="${SCORES_PORT:-8001}"
SCORES_URL="http://127.0.0.1:${SCORES_PORT}"
NEEDED_MB=2500

export DEBIAN_FRONTEND=noninteractive
msg(){ printf '\n==> %s\n' "$*"; }
die(){ printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# set_setting NAME VALUE: changes the line in Sonic's settings, or adds it (an older installation has none).
set_setting() {
  if grep -q "^$1=" "$SONIC_ENV"; then
    sed -i "s|^$1=.*|$1=$2|" "$SONIC_ENV"
  else
    [[ -z "$(tail -c1 "$SONIC_ENV")" ]] || echo >>"$SONIC_ENV"
    printf '%s=%s\n' "$1" "$2" >>"$SONIC_ENV"
  fi
}

[[ $EUID -eq 0 ]] || die "Run this script as root."
[[ -f "$SONIC_ENV" ]] || die "No Demucs API installation found."

if [[ ! -x "$SCORES_DIR/.venv/bin/uvicorn" ]]; then
  free_mb=$(df -Pm /opt | awk 'NR==2 {print $4}')
  (( free_mb >= NEEDED_MB )) || die "PDF conversion needs ${NEEDED_MB} MB of free disk to install; this container has ${free_mb} MB."
fi

msg "Installing the sheet music converter's system packages"
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl python3 python3-venv libgomp1 libglib2.0-0

msg "Downloading the sheet music converter"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
curl -fsSL "$ARCHIVE_URL" -o "$work/repository.tar.gz"
tar -xzf "$work/repository.tar.gz" -C "$work" --strip-components=1 --wildcards '*/scores'
[[ -f "$work/scores/server.py" ]] || die "The converter isn't in $ARCHIVE_URL"

msg "Installing its Python environment"
mkdir -p "$SCORES_DIR"
[[ -x "$SCORES_DIR/.venv/bin/python" ]] || python3 -m venv "$SCORES_DIR/.venv"
"$SCORES_DIR/.venv/bin/pip" install -q --no-cache-dir -r "$work/scores/requirements.txt"

# Reading a sheet downloads the models, kept in the environment, and proves that the converter works here before the one
# that is running is replaced.
msg "Reading a test sheet"
HOME="$work" PYTHONDONTWRITEBYTECODE=1 "$SCORES_DIR/.venv/bin/python" "$work/scores/convert.py" \
  "$work/scores/tests/one-voice.pdf" "$work/out" >/dev/null
[[ -s "$work/out/score.musicxml" ]] || die "The converter made nothing from its test sheet."

id "$SCORES_USER" >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SCORES_USER"
if [[ ! -s "$SCORES_ENV" ]]; then
  (umask 077; printf 'SCORES_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" >"$SCORES_ENV")
fi

cat >/etc/systemd/system/songverse-scores.service <<EOFSVC
[Unit]
Description=Songverse Sonic: sheet music converter
After=network.target

[Service]
Type=simple
User=${SCORES_USER}
Group=${SCORES_USER}
WorkingDirectory=${SCORES_DIR}/app
EnvironmentFile=${SCORES_ENV}
Environment=HOME=/tmp PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=${SCORES_DIR}/.venv/bin/uvicorn server:app --host 127.0.0.1 --port ${SCORES_PORT} --no-proxy-headers
Restart=on-failure
RestartSec=5
# Separating stems comes first: the converter gives way for the processor, and is what stops if memory runs out.
Nice=10
OOMScoreAdjust=500
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true

[Install]
WantedBy=multi-user.target
EOFSVC

msg "Starting the sheet music converter"
systemctl stop songverse-scores 2>/dev/null || true
rm -rf -- /opt/songverse-scores/app
cp -r "$work/scores" "$SCORES_DIR/app"
chown -R root:root "$SCORES_DIR"
chmod -R u=rwX,go=rX "$SCORES_DIR/app"
systemctl daemon-reload
systemctl enable --quiet songverse-scores
systemctl start songverse-scores
for _ in $(seq 1 30); do
  curl -fsS "$SCORES_URL/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS "$SCORES_URL/health" >/dev/null || die "The converter doesn't answer: see journalctl -u songverse-scores"

# Written once: turned off or pointed elsewhere by hand afterwards, Sonic's settings stay as they are.
key=$(sed -n 's/^SCORES_KEY=//p' "$SCORES_ENV")
if ! grep -qxF "DEMUX_SCORES_KEY=$key" "$SONIC_ENV"; then
  set_setting DEMUX_SCORES_URL "$SCORES_URL"
  set_setting DEMUX_SCORES_KEY "$key"
fi
msg "The sheet music converter is ready"
