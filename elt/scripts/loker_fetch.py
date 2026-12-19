#!/usr/bin/env python3
"""Wrapper cron digest: delegasi ke pipeline monorepo (elt/).

Stdout format dipertahankan: baris JSON session_id + daftar kandidat.
Rollback: restore copy wrapper sebelum cutover (atau
~/.hermes/profiles/loker/scripts/loker_fetch_legacy.py).
"""
import os
import sys

REPO = "/home/evan/developer/personal/loker/elt"
UV = "/home/evan/.local/bin/uv"


def main():
    cmd = [UV, "run", "--quiet", "--project", REPO, "loker-pipeline", "digest", *sys.argv[1:]]
    env = os.environ.copy()
    if "SSL_CERT_FILE" not in env:
        env["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"
    os.execvpe(cmd[0], cmd, env)


if __name__ == "__main__":
    main()
