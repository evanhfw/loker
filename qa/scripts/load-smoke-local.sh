#!/usr/bin/env bash
# Local deterministic load/perf smoke stack:
#   temp Postgres (gold.public_job fixture) + Go API + Python AI + built web + mock API.
# Usage: qa/scripts/load-smoke-local.sh
# Env: REQUESTS (30), CONCURRENCY (6), JSON_OUT (qa/reports/load-smoke.json)
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
workdir="$(mktemp -d "${TMPDIR:-/tmp}/loker-load-smoke.XXXXXX")"
pids=()

cleanup() {
  for pid in "${pids[@]}"; do
    kill "${pid}" 2>/dev/null || true
  done
  sleep 0.2
  for pid in "${pids[@]}"; do
    kill -9 "${pid}" 2>/dev/null || true
  done
  if [[ -f "${workdir}/pgdata/postmaster.pid" ]]; then
    pg_ctl -D "${workdir}/pgdata" -m immediate stop >/dev/null 2>&1 || true
  fi
  rm -rf "${workdir}"
}
trap cleanup EXIT INT TERM

for bin in initdb pg_ctl psql python3 node bun; do
  command -v "${bin}" >/dev/null 2>&1 || { echo "load-smoke-local: missing ${bin}" >&2; exit 127; }
done
[[ -x "${repo_root}/python/.venv/bin/python" ]] || {
  echo "load-smoke-local: run (cd python && uv sync --frozen) first" >&2
  exit 1
}

free_port() {
  python3 - <<'PY'
import socket
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1])
sock.close()
PY
}

pg_port="$(free_port)"
mock_port="$(free_port)"
web_port="$(free_port)"
api_port="$(free_port)"
ai_port="$(free_port)"

initdb -D "${workdir}/pgdata" -A trust -U postgres --no-locale -E UTF8 >/dev/null
pg_ctl -D "${workdir}/pgdata" -l "${workdir}/postgres.log" \
  -o "-p ${pg_port} -h 127.0.0.1 -k ${workdir}" -w start >/dev/null
psql -h 127.0.0.1 -p "${pg_port}" -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE loker;" >/dev/null
psql -h 127.0.0.1 -p "${pg_port}" -U postgres -d loker -v ON_ERROR_STOP=1 \
  -f "${repo_root}/qa/fixtures/load_smoke_gold.sql" >/dev/null

(cd "${repo_root}/go" && go build -o "${workdir}/loker-api" ./cmd/api)
(cd "${repo_root}/web" && bun run build >/dev/null)

env -C "${repo_root}/qa/e2e" PORT="${mock_port}" bun mock-api.ts >"${workdir}/mock.log" 2>&1 &
pids+=("$!")
env -C "${repo_root}/web" HOST=127.0.0.1 PORT="${web_port}" \
  PUBLIC_API_ORIGIN="http://127.0.0.1:${mock_port}" \
  PUBLIC_WEB_ORIGIN="http://127.0.0.1:${web_port}" \
  PUBLIC_APP_ORIGIN="http://127.0.0.1:3411" \
  OTEL_SDK_DISABLED=true node dist/server/entry.mjs >"${workdir}/web.log" 2>&1 &
pids+=("$!")
env -C "${repo_root}/go" PORT="${api_port}" \
  GOLD_DATABASE_URL="postgres://postgres@127.0.0.1:${pg_port}/loker?sslmode=disable" \
  AI_BASE_URL="http://127.0.0.1:${ai_port}" \
  OTEL_SDK_DISABLED=true "${workdir}/loker-api" >"${workdir}/api.log" 2>&1 &
pids+=("$!")
env -C "${repo_root}/python" OTEL_SDK_DISABLED=true APP_ENV=test \
  .venv/bin/python -m uvicorn loker_ai.main:app --host 127.0.0.1 --port "${ai_port}" \
  >"${workdir}/ai.log" 2>&1 &
pids+=("$!")

ready=false
for _ in $(seq 1 100); do
  if curl -sf "http://127.0.0.1:${web_port}/healthz" >/dev/null \
    && curl -sf "http://127.0.0.1:${api_port}/healthz" >/dev/null \
    && curl -sf "http://127.0.0.1:${ai_port}/healthz" >/dev/null \
    && curl -sf "http://127.0.0.1:${api_port}/v1/jobs?limit=20" >/dev/null; then
    ready=true
    break
  fi
  sleep 0.2
done
if [[ "${ready}" != "true" ]]; then
  echo "load-smoke-local: stack did not become ready" >&2
  for log in mock web api ai; do
    echo "--- ${log}.log ---" >&2
    tail -20 "${workdir}/${log}.log" >&2 || true
  done
  exit 1
fi

cd "${repo_root}"
bun qa/scripts/load-smoke.mjs \
  --web "http://127.0.0.1:${web_port}" \
  --api "http://127.0.0.1:${api_port}" \
  --ai "http://127.0.0.1:${ai_port}" \
  --requests "${REQUESTS:-30}" \
  --concurrency "${CONCURRENCY:-6}" \
  --json "${JSON_OUT:-qa/reports/load-smoke.json}"
