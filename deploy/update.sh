#!/bin/sh
# Update a deployed schiffts-api from this checkout: test, build, copy, install, restart, check.
# Usage: deploy/update.sh [ssh-host]      (default: hetzner-pi)
# Run it from the project root. `sudo` on the server asks for your password.
set -eu

HOST=${1:-hetzner-pi}
cd "$(dirname "$0")/.."

echo "== tests"
.venv/bin/python -m unittest discover -s tests

echo "== build"
rm -rf dist && .venv/bin/pip wheel -q --no-deps -w dist .
WHEEL=$(ls dist/schiffts-*.whl)
NAME=$(basename "$WHEEL")

echo "== copy $NAME to $HOST"
scp -q "$WHEEL" "$HOST:/tmp/$NAME"

echo "== install and restart"
# The previous wheels stay in /opt/schiffts/wheels, so a rollback is one command (see docs/deploy.md).
ssh -t "$HOST" "
  set -e
  sudo install -d -o schiffts -g schiffts /opt/schiffts/wheels
  sudo install -o schiffts -g schiffts -m 644 /tmp/$NAME /opt/schiffts/wheels/$NAME && rm /tmp/$NAME
  sudo -u schiffts /opt/schiffts/venv/bin/pip install -q --force-reinstall --no-deps '/opt/schiffts/wheels/$NAME[api]'
  sudo systemctl restart schiffts-api
  sleep 3
  systemctl is-active schiffts-api
  curl -fsS localhost:8080/healthz
"
echo "== done: $NAME"
