#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "usage: $0 <web|app|api|ai> <image>" >&2
  exit 2
}

[[ $# -eq 2 ]] || usage
service="$1"
image="$2"

case "$service" in
  web) port=4321 ;;
  app) port=3000 ;;
  api|ai) port=8080 ;;
  *) usage ;;
esac

container="smoke-${service}-$$"
worker_container=""
cleanup() {
  docker rm -f "$container" $worker_container >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  echo "smoke($service): $*" >&2
  docker logs "$container" >&2 2>/dev/null || true
  exit 1
}

user="$(docker inspect --format '{{.Config.User}}' "$image")"
case "$user" in
  nonroot*|65532*) ;;
  *) fail "image must run as non-root (Config.User=$user)" ;;
esac

docker run -d --name "$container" --publish "127.0.0.1::${port}" "$image" >/dev/null
host_port="$(docker port "$container" "${port}/tcp" | head -n1 | awk -F: '{print $NF}')"
base="http://127.0.0.1:${host_port}"

wait_http() {
  local path="$1"
  local code=""
  for _ in $(seq 1 30); do
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 2 "${base}${path}" 2>/dev/null || true)"
    [[ "$code" == "200" ]] && return 0
    sleep 1
  done
  fail "GET ${path} did not return 200 (last=${code:-none})"
}

case "$service" in
  web)
    wait_http /healthz
    wait_http /
    docker exec "$container" /nodejs/bin/node -e "fetch('http://127.0.0.1:4321/healthz', { signal: AbortSignal.timeout(4000) }).then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))" \
      || fail "container healthcheck command failed"
    ;;
  app)
    wait_http /healthz
    wait_http /
    wait_http /login
    docker exec "$container" /nodejs/bin/node -e "fetch('http://127.0.0.1:3000/healthz', { signal: AbortSignal.timeout(4000) }).then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))" \
      || fail "container healthcheck command failed"
    ;;
  api)
    wait_http /healthz
    docker exec "$container" /app/loker-api -healthcheck \
      || fail "container healthcheck command failed"
    ;;
  ai)
    wait_http /healthz
    docker exec "$container" /usr/bin/python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)" \
      || fail "container healthcheck command failed"
    worker_container="smoke-worker-$$"
    docker run -d --name "$worker_container" "$image" -m loker_ai.worker >/dev/null
    sleep 2
    [[ "$(docker inspect --format '{{.State.Running}}' "$worker_container")" == "true" ]] \
      || fail "worker exited instead of staying running"
    docker logs "$worker_container" 2>&1 | grep -q "loker-ai worker started" \
      || fail "worker startup log missing"
    docker stop -t 10 "$worker_container" >/dev/null
    docker logs "$worker_container" 2>&1 | grep -q "loker-ai worker stopped" \
      || fail "worker did not stop cleanly on SIGTERM"
    docker rm "$worker_container" >/dev/null
    worker_container=""
    ;;
esac

echo "smoke($service): OK (${image}, user=${user})"
