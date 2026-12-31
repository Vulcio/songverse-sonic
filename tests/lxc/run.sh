#!/usr/bin/env bash
# Runs check.sh in a Debian 13 container with systemd, standing in for the LXC. The scripts are downloaded from GitHub, as
# `update` does, so the commit to test must be pushed.   tests/lxc/run.sh [commit]
set -Eeuo pipefail
cd "$(dirname "$0")"
commit="${1:-$(git rev-parse HEAD)}"
name="sonic-lxc-check-$$"

docker build -q -t sonic-lxc-check - <<'DOCKERFILE'
FROM debian:13
RUN apt-get update && apt-get install -y --no-install-recommends systemd dbus ca-certificates curl python3 iproute2
CMD ["/usr/lib/systemd/systemd"]
DOCKERFILE
trap 'docker rm -f "$name" >/dev/null' EXIT
docker run -d --name "$name" --privileged --cgroupns=private --tmpfs /run --tmpfs /run/lock sonic-lxc-check >/dev/null
docker cp -q check.sh "$name:/root/check.sh"
# systemd takes a moment to answer at all; before that, systemctl fails at once instead of waiting
for _ in $(seq 60); do
  docker exec "$name" test -S /run/systemd/private && break
  sleep 0.5
done
docker exec "$name" systemctl is-system-running --wait || true
docker exec "$name" bash /root/check.sh "$commit"
