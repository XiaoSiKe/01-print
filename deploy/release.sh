#!/usr/bin/env bash
# Installed by an administrator as /usr/local/sbin/01-print-deploy.
# The CI key is restricted to this command in authorized_keys.
set -euo pipefail
umask 022
request=${SSH_ORIGINAL_COMMAND:-}
if [[ ! "$request" =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
  echo 'Expected: deploy <40-character commit SHA>' >&2
  exit 2
fi
revision=${BASH_REMATCH[1]}
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo 'Release requires Python 3.10 or newer.' >&2
  exit 1
fi
base=/opt/01-huoye
exec 9>"$base/deploy.lock"
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }
repository="$base/repository.git"
if [[ ! -d "$repository" ]]; then
  git init --bare "$repository"
  git --git-dir="$repository" remote add origin https://github.com/XiaoSiKe/01-print.git
fi
git --git-dir="$repository" fetch --no-tags origin main
[[ $(git --git-dir="$repository" rev-parse FETCH_HEAD) == "$revision" ]] || {
  echo 'The checked commit is no longer main; refusing stale deployment.' >&2
  exit 1
}
previous=$(readlink -f "$base/current")
target="$base/releases/$revision"
if [[ "$previous" == "$target" ]]; then
  echo "Already deployed: $revision"
  exit 0
fi
[[ ! -e "$target" ]] || { echo 'Release directory already exists; inspect it before retrying.' >&2; exit 1; }
mkdir "$target"
git --git-dir="$repository" archive "$revision" | tar -x -C "$target"
printf '%s\n' "$revision" > "$target/REVISION"
python3 -m venv "$target/.venv"
"$target/.venv/bin/python" -m pip install --disable-pip-version-check -r "$target/requirements.txt"
"$target/.venv/bin/python" -m pip check
(
  cd "$target"
  PYTHONDONTWRITEBYTECODE=1 "$target/.venv/bin/python" -m unittest discover -s tests -v
)
chown -R root:root "$target"
chmod -R go-w "$target"
# The first web release used a shared venv; retain it for rollback.
if [[ ! -e "$previous/.venv" ]]; then
  ln -s "$base/venv" "$previous/.venv"
fi
rollback() {
  echo "Deployment failed; restoring $previous" >&2
  ln -sfn "$previous" "$base/current.next"
  mv -Tf "$base/current.next" "$base/current"
  systemctl restart 01-huoye.service
  curl --fail --silent --show-error --retry 5 --retry-connrefused --retry-delay 1 \
    -H 'Host: print.01aiedu.com' http://127.0.0.1:8840/api/health
}
trap rollback ERR
ln -sfn "$target" "$base/current.next"
mv -Tf "$base/current.next" "$base/current"
systemctl restart 01-huoye.service
curl --fail --silent --show-error --retry 10 --retry-connrefused --retry-delay 1 \
  -H 'Host: print.01aiedu.com' http://127.0.0.1:8840/api/health \
  | "$target/.venv/bin/python" -c 'import json, sys; h=json.load(sys.stdin); assert h["ok"] and h["mode"] == "online" and h["revision"] == sys.argv[1]' "$revision"
trap - ERR
echo "Deployed: $revision"
