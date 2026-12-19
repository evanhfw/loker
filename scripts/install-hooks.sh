#!/usr/bin/env bash
set -euo pipefail
root=$(git rev-parse --show-toplevel)
chmod +x "$root/.githooks/pre-commit" "$root/scripts/pre-commit" "$root/scripts/secret_scan.py"
git -C "$root" config core.hooksPath .githooks
echo "Installed git hooks from .githooks (core.hooksPath=.githooks)."
