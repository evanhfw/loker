#!/usr/bin/env bash
# Enable GitHub secret scanning, push protection, and Dependabot alerts/updates.
# Default is --dry-run; --apply requires an authenticated gh CLI (never run in CI).
set -euo pipefail

usage() {
  cat <<'EOF'
usage: github_security.sh [--dry-run|--apply|--check] [owner/repo ...]

Default repos when none are given:
  evanhfw/loker evanhfw/homelab-docker evanhfw/loker-pipeline

--dry-run  print the gh commands without contacting GitHub (default)
--apply    enable secret scanning, push protection, Dependabot alerts and security updates
--check    read-only verification of the same settings (exits 1 if any are missing)
EOF
}

mode=dry-run
repos=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) mode=dry-run ;;
    --apply) mode=apply ;;
    --check) mode=check ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) repos+=("$1") ;;
  esac
  shift
done
if [[ ${#repos[@]} -eq 0 ]]; then
  repos=(evanhfw/loker evanhfw/homelab-docker evanhfw/loker-pipeline)
fi

payload='{"security_and_analysis":{"secret_scanning":{"status":"enabled"},"secret_scanning_push_protection":{"status":"enabled"},"secret_scanning_non_provider_patterns":{"status":"enabled"},"secret_scanning_validity_checks":{"status":"enabled"}}}'

for repo in "${repos[@]}"; do
  if [[ ! "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
    echo "invalid repository: $repo (expected owner/repo)" >&2
    exit 2
  fi
  if [[ "$mode" == "dry-run" ]]; then
    echo "gh api -X PATCH repos/$repo --input - <<< '$payload'"
    echo "gh api -X PUT repos/$repo/vulnerability-alerts"
    echo "gh api -X PUT repos/$repo/automated-security-fixes"
    continue
  fi
  command -v gh >/dev/null 2>&1 || { echo "gh CLI is required for --$mode" >&2; exit 1; }
  if [[ "$mode" == "apply" ]]; then
    status=0
    if printf '%s\n' "$payload" | gh api -X PATCH "repos/$repo" --input - >/dev/null; then
      echo "ok security_and_analysis $repo"
    else
      echo "FAIL security_and_analysis $repo (check admin permission/plan)" >&2
      status=1
    fi
    if gh api -X PUT "repos/$repo/vulnerability-alerts" >/dev/null; then
      echo "ok dependabot alerts $repo"
    else
      echo "FAIL dependabot alerts $repo" >&2
      status=1
    fi
    if gh api -X PUT "repos/$repo/automated-security-fixes" >/dev/null; then
      echo "ok dependabot security updates $repo"
    else
      echo "FAIL dependabot security updates $repo" >&2
      status=1
    fi
    if [[ "$status" -ne 0 ]]; then
      exit 1
    fi
  else
    status=0
    settings=$(gh api "repos/$repo" --jq '[.private, (.security_and_analysis.secret_scanning.status // "disabled"), (.security_and_analysis.secret_scanning_push_protection.status // "disabled")] | @tsv')
    IFS=$'\t' read -r private scanning push <<<"$settings"
    echo "$repo private=$private secret_scanning=$scanning push_protection=$push"
    [[ "$scanning" == "enabled" ]] || status=1
    [[ "$push" == "enabled" ]] || status=1
    if gh api "repos/$repo/vulnerability-alerts" >/dev/null 2>&1; then
      echo "ok dependabot alerts $repo"
    else
      echo "FAIL dependabot alerts disabled $repo" >&2
      status=1
    fi
    if gh api "repos/$repo/automated-security-fixes" >/dev/null 2>&1; then
      echo "ok dependabot security updates $repo"
    else
      echo "FAIL dependabot security updates disabled $repo" >&2
      status=1
    fi
    [[ "$status" -eq 0 ]] || exit 1
  fi
done
