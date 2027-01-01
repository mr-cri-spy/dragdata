#!/usr/bin/env bash
# Starts compose.datagram.yml as a company would, keeps a workspace and a file in it, backs it up, and takes the backup over on
# an empty second copy. Needs Docker and the image datagram:local. It removes only the two copies that it makes itself.
set -euo pipefail
cd "$(dirname "$0")/.."

jar="$(mktemp)"
one() { DATAGRAM_PORT=18765 docker compose -p datagram-check-one -f compose.datagram.yml "$@"; }
two() { DATAGRAM_PORT=18766 docker compose -p datagram-check-two -f compose.datagram.yml "$@"; }
saved=""
done_with_it() {
  one down -v > /dev/null 2>&1 || true
  two down -v > /dev/null 2>&1 || true
  if [ -n "$saved" ]; then rm -f -- "backups/$saved"; fi
}
ask() { curl -fsS -b "$jar" -c "$jar" -H 'x-datagram-client: web' -H 'content-type: application/json' "$@"; }
sign_in() { ask "http://localhost:$1/api/dg/auth/login" -d "{\"email\":\"owner@example.com\",\"password\":\"$word\"}" > /dev/null; }
trap done_with_it EXIT
done_with_it
mkdir -p backups

one up -d --no-build --wait
word="$(one exec -T app python -m dragdata.datagram.own_computer password owner@example.com < /dev/null | sed -n 's/^    //p')"
sign_in 18765
ask http://localhost:18765/api/dg/workspaces -d '{"name":"Kept in the backup"}' > /dev/null
one exec -T app sh -c 'mkdir -p /data/files && echo kept > /data/files/check.txt' < /dev/null
saved="$(one run --rm -T backup < /dev/null | sed -n 's#^Saved as backups/##p')"
test -s "backups/$saved"

two up -d --no-build --wait
if two run --rm -T restore "$saved" < /dev/null; then echo "It restored under a running DataGram"; exit 1; fi
two stop app
two run --rm -T restore "$saved" < /dev/null
two up -d --no-build --wait
sign_in 18766 # the same password, so the accounts came along
ask http://localhost:18766/api/dg/workspaces | grep -q "Kept in the backup"
test "$(two exec -T app cat /data/files/check.txt < /dev/null)" = kept

# Nobody else on the network can open it.
test "$(docker port datagram-check-one-app-1)" = "8000/tcp -> 127.0.0.1:18765"
echo "DataGram on your own computer: started, backed up and restored"
