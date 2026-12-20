#!/usr/bin/env bash
# Ephemeral Postgres lifecycle for deterministic Go API integration tests.
# Usage: qa/scripts/test-db.sh [command...]
# Runs the command from go/ (default: go test ./...).
# Creates a throwaway cluster + database named loker_app, exports TEST_DATABASE_URL,
# runs the command, then stops and deletes the cluster (success or failure).
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
workdir="$(mktemp -d "${TMPDIR:-/tmp}/loker-test-db.XXXXXX")"
data_dir="${workdir}/data"
log_file="${workdir}/postgres.log"
port=""

cleanup() {
  if [[ -f "${data_dir}/postmaster.pid" ]]; then
    pg_ctl -D "${data_dir}" -m immediate stop >/dev/null 2>&1 || true
  fi
  rm -rf "${workdir}"
}
trap cleanup EXIT INT TERM

for bin in initdb pg_ctl psql python3; do
  if ! command -v "${bin}" >/dev/null 2>&1; then
    echo "test-db: missing required binary: ${bin}" >&2
    exit 127
  fi
done

port="$(python3 - <<'PY'
import socket
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1])
sock.close()
PY
)"

initdb -D "${data_dir}" -A trust -U postgres --no-locale -E UTF8 >/dev/null
pg_ctl -D "${data_dir}" -l "${log_file}" \
  -o "-p ${port} -h 127.0.0.1 -k ${workdir}" -w start >/dev/null
psql -h 127.0.0.1 -p "${port}" -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE loker_app;" >/dev/null

export TEST_DATABASE_URL="postgres://postgres@127.0.0.1:${port}/loker_app?sslmode=disable"
export PGHOST=127.0.0.1
export PGPORT="${port}"
export PGUSER=postgres
export PGDATABASE=loker_app

cd "${repo_root}/go"
if [[ $# -eq 0 ]]; then
  go test ./...
else
  "$@"
fi
