#!/usr/bin/env bash
# Runs on sumo-jkt in /opt/loker-staging or /opt/loker. Never checks out the repo.
set -euo pipefail

usage() {
  echo "usage: $0 <staging|production> <40-char-lowercase-sha>" >&2
  exit 2
}

fail() {
  echo "deploy: $*" >&2
  exit 1
}

[[ $# -eq 2 ]] || usage
environment="$1"
tag="$2"

[[ "$tag" =~ ^[0-9a-f]{40}$ ]] || fail "image tag must be a full lowercase 40-char commit SHA"
case "$environment" in
  staging)
    deploy_dir=/opt/loker-staging
    project=loker-staging
    services="web app api ai worker"
    ;;
  production)
    deploy_dir=/opt/loker
    project=loker-prod
    services="web app api ai worker"
    ;;
  *) usage ;;
esac

command -v docker >/dev/null 2>&1 || fail "docker is not installed"
command -v curl >/dev/null 2>&1 || fail "curl is required for post-deploy health checks"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 is required"
cd "$deploy_dir"
[[ -f compose.yml ]] || fail "$deploy_dir/compose.yml is missing"
[[ -f .env ]] || fail "$deploy_dir/.env is missing (create mode 600 with host-local values)"
[[ "$(stat -c '%a' .env)" == "600" ]] || fail "$deploy_dir/.env must be mode 600"
docker network inspect pg-shared-net >/dev/null 2>&1 || fail "external Docker network pg-shared-net is missing"

compose=(docker compose -p "$project" -f compose.yml)
export IMAGE_TAG="$tag"

"${compose[@]}" config --quiet
echo "Deploying ${environment} ${tag} to ${project} (${deploy_dir})..."
"${compose[@]}" pull

if ! "${compose[@]}" up -d --remove-orphans --wait --wait-timeout 120; then
  echo "deploy: compose up failed for ${project}; recent status and logs:" >&2
  "${compose[@]}" ps -a >&2 || true
  "${compose[@]}" logs --tail=100 --no-color >&2 || true
  exit 1
fi

for svc in $services; do
  cid="$("${compose[@]}" ps -q "$svc")"
  [[ -n "$cid" ]] || fail "$svc has no container"
  read -r state health restarts < <(docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{.RestartCount}}' "$cid")
  echo "  ${svc}: state=${state} health=${health} restarts=${restarts}"
  [[ "$state" == "running" ]] || fail "$svc state is ${state}"
  [[ "$restarts" == "0" ]] || fail "$svc has restarted ${restarts} time(s)"
  if [[ "$svc" != "worker" ]]; then
    [[ "$health" == "healthy" ]] || fail "$svc health is ${health}"
  fi
done

http_check() {
  local svc="$1" internal_port="$2" path="$3"
  local addr
  addr="$("${compose[@]}" port "$svc" "$internal_port" | head -n1)"
  [[ "$addr" == 127.0.0.1:* ]] || fail "$svc port ${internal_port} is not loopback-bound (${addr})"
  curl -fsS --max-time 5 "http://${addr}${path}" >/dev/null || fail "$svc ${path} failed via ${addr}"
  echo "  http ${svc} ${path} 200 (${addr})"
}

http_check web 4321 /healthz
http_check web 4321 /
http_check app 3000 /healthz
http_check app 3000 /
http_check app 3000 /login
http_check api 8080 /healthz
http_check ai 8080 /healthz

if ! "${compose[@]}" exec -T app /nodejs/bin/node -e \
  "const net=require('net');const s=net.connect({host:'pg-shared',port:5432,timeout:3000});s.on('connect',()=>{s.end();process.exit(0)});s.on('timeout',()=>{console.error('timeout');process.exit(1)});s.on('error',(e)=>{console.error(e.message);process.exit(1)});"; then
  fail "app cannot reach pg-shared:5432"
fi
echo "  network app -> pg-shared:5432 OK"

echo "Running containers for ${project}:"
docker ps --filter "label=com.docker.compose.project=${project}" --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'

previous=""
[[ -f .release ]] && previous="$(cat .release)"
tmp="$(mktemp .release.tmp.XXXXXX)"
printf '%s\n' "$tag" >"$tmp"
chmod 644 "$tmp"
if [[ -n "$previous" && "$previous" != "$tag" ]]; then
  printf '%s\n' "$previous" >.release.previous.tmp
  chmod 644 .release.previous.tmp
  mv -f .release.previous.tmp .release.previous
fi
mv -f "$tmp" .release

echo "Startup logs (tail):"
"${compose[@]}" logs --tail=5 --no-color
echo "Deployed ${environment} ${tag} to ${project}."
