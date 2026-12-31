#!/usr/bin/env bash
# Inside the container: an older Sonic installation (a stand-in service, its PyTorch left out) is updated by ct/demucs-api.sh.
set -Eeuo pipefail
commit="$1"
conf=/etc/demucs-api

fail(){ echo "FAIL $*"; journalctl -u songverse-scores --no-pager 2>/dev/null | tail -20; exit 1; }
passed(){ echo "OK   $*"; }
setting(){ sed -n "s/^$1=//p" "$conf/demucs-api.env"; }
# update TEXT: runs the update in a terminal, as a person does. Without TEXT, as a script does.
update() {
  local run="bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Vulcio/songverse-sonic/$commit/ct/demucs-api.sh)\""
  if [[ $# -gt 0 ]]; then script -qec "$run" /dev/null <<<"$1"; else bash -c "$run" </dev/null; fi
}

mkdir -p "$conf" /opt/demucs-api/.venv/bin
ln -s /bin/true /opt/demucs-api/.venv/bin/python
ln -s /bin/true /opt/demucs-api/.venv/bin/pip
printf 'DEMUX_API_KEY=k\nDEMUX_PORT=8000' >"$conf/demucs-api.env"   # no line for the converter, no last newline
chmod 640 "$conf/demucs-api.env"
printf 'DEMUX_API_REPO=bricedupuy/songverse-sonic\nDEMUX_API_BRANCH=%s\n' "$commit" >"$conf/repository.env"
cat >/etc/systemd/system/demucs-api.service <<'UNIT'
[Service]
EnvironmentFile=/etc/demucs-api/demucs-api.env
ExecStart=/bin/sleep infinity
UNIT
systemctl daemon-reload
systemctl start demucs-api

update >/tmp/log 2>&1 || { cat /tmp/log; fail "an update with nobody to ask"; }
[[ ! -e /opt/songverse-scores ]] && grep -q "PDF conversion isn't installed" /tmp/log || fail "nobody to ask: not installed, and says how"
passed "with nobody to ask, it isn't installed, and says how"
grep -qx "DEMUX_API_REPO=Vulcio/songverse-sonic" "$conf/repository.env" || fail "the repository's old address"
passed "the repository's old address is corrected"

update n >/tmp/log 2>&1 || { cat /tmp/log; fail "answering no"; }
grep -q "Add PDF conversion?" /tmp/log && [[ ! -e /opt/songverse-scores ]] || fail "answering no"
passed "answering no: asked, not installed"

update y >/tmp/log 2>&1 || { cat /tmp/log; fail "answering yes"; }
systemctl is-active --quiet songverse-scores || { cat /tmp/log; fail "answering yes: the converter runs"; }
passed "answering yes: the converter runs"
[[ "$(setting DEMUX_SCORES_URL)" == "http://127.0.0.1:8001" && "$(setting DEMUX_API_KEY)" == "k" && "$(setting DEMUX_PORT)" == "8000" ]] \
  || fail "Sonic's settings: $(cat "$conf/demucs-api.env")"
[[ "$(stat -c %a "$conf/demucs-api.env") $(stat -c %a "$conf/scores.env")" == "640 600" ]] || fail "the settings' permissions"
passed "Sonic's settings name it, the others unchanged"
key=$(setting DEMUX_SCORES_KEY)
pid=$(systemctl show -p MainPID --value demucs-api)
tr '\0' '\n' <"/proc/$pid/environ" | grep -qx "DEMUX_SCORES_KEY=$key" || fail "Sonic was started again with the key"
passed "Sonic was started again with them"

sheet=/opt/songverse-scores/app/tests/one-voice.pdf
[[ "$(curl -s -o /dev/null -w '%{http_code}' -F "file=@$sheet" "$(setting DEMUX_SCORES_URL)/convert")" == 401 ]] || fail "no key: refused"
curl -fsS -H "X-API-Key: $key" -F "file=@$sheet" "$(setting DEMUX_SCORES_URL)/convert" | grep -q score-partwise || fail "a PDF converts"
passed "with the key, a PDF converts; without it, it's refused"
[[ "$(stat -c %U "/proc/$(systemctl show -p MainPID --value songverse-scores)")" == songverse-scores ]] || fail "its own account"
[[ "$(ss -Hltn 'sport = :8001' | awk '{print $4}')" == "127.0.0.1:8001" ]] || fail "only this container reaches it"
passed "under an account of its own, reached from this container only"

echo changed >/opt/songverse-scores/app/README.md
update >/tmp/log 2>&1 || { cat /tmp/log; fail "updating again"; }
[[ "$(setting DEMUX_SCORES_KEY)" == "$key" ]] && ! grep -qx changed /opt/songverse-scores/app/README.md \
  && systemctl is-active --quiet songverse-scores || { cat /tmp/log; fail "updating again"; }
passed "a later update brings it up to date without asking, with the same key"

sed -i 's/^DEMUX_SCORES_URL=.*/DEMUX_SCORES_URL=/' "$conf/demucs-api.env"
update >/dev/null 2>&1
[[ -z "$(setting DEMUX_SCORES_URL)" ]] || fail "turned off by hand"
passed "turned off by hand, it stays off"

du -sh /opt/songverse-scores | sed 's/^/     disk: /'
