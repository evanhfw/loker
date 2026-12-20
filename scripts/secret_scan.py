#!/usr/bin/env python3
"""Fast secret screening for staged/tracked files and stdin.

CI runs gitleaks with .gitleaks.toml as the full-history gate. This stdlib
scanner powers the git pre-commit hook (fallback when gitleaks is absent) and
the tracked-file check. It never prints secret values.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SENSITIVE_SUFFIXES = (
    "API_KEY",
    "APIKEY",
    "ACCESS_KEY_ID",
    "ACCESS_KEY",
    "SECRET_ACCESS_KEY",
    "SECRET_KEY",
    "CLIENT_SECRET",
    "PASSWORD",
    "TOKEN",
    "PRIVATE_KEY",
    "HMAC_KEY",
    "SECRET",
)
SENSITIVE_EXACT = {
    "TIA_ALGOLIA_APP_ID",
    "TELEGRAM_CHAT_ID",
    "GOOGLE_CLIENT_ID",
    "R2_ACCOUNT_ID",
    "TS_OAUTH_CLIENT_ID",
    "RTSP_USER",
    "DEPLOY_SSH_KEY",
}
LOWERCASE_CONFIG_KEYS = {
    "api_key",
    "api-key",
    "apikey",
    "client_secret",
    "password",
    "secret",
    "token",
    "access_token",
    "refresh_token",
}
PLACEHOLDER_VALUES = {
    "changeme",
    "change-me",
    "placeholder",
    "redacted",
    "todo",
    "xxx",
    "none",
    "null",
    "~",
}

PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN " + r"(?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}\b")),
    ("postgres-url-password", re.compile(r"(?i)\bpostgres(?:ql)?://[^\s/:@<>]+:([^\s/@<>]{6,})@")),
    ("rtsp-url-password", re.compile(r"(?i)\brtsps?://[^\s/:@<>]+:([^\s/@<>]{4,})@")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("oauth-client-secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}\b")),
    ("llm-api-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
)
ASSIGNMENT_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*([:=])(?!=)\s*(.*)$")
INLINE_SENSITIVE_RE = re.compile(
    r"""(?:^|[^A-Za-z0-9_])["']?(?:export\s+)?"""
    r"""((?:[A-Z][A-Z0-9_]*_)?(?:API_KEY|APIKEY|ACCESS_KEY_ID|ACCESS_KEY|"""
    r"""SECRET_ACCESS_KEY|SECRET_KEY|CLIENT_SECRET|SECRET|PASSWORD|TOKEN|"""
    r"""PRIVATE_KEY|HMAC_KEY)|TIA_ALGOLIA_APP_ID|TELEGRAM_CHAT_ID|GOOGLE_CLIENT_ID|"""
    r"""R2_ACCOUNT_ID|TS_OAUTH_CLIENT_ID|RTSP_USER|DEPLOY_SSH_KEY)["']?\s*[:=]\s*"""
    r"""["']?([^\s"'#<>${},;]{8,})"""
)
FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".secret", ".dump")


def _unquote(value: str) -> str:
    value = re.sub(r"\s+#.*$", "", value.strip()).strip()
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        value = value[1:-1].strip()
    return value


def is_placeholder(value: str) -> bool:
    value = _unquote(value)
    if not value:
        return True
    if (value.startswith("<") and value.endswith(">")) or value.startswith(("${", "${{", "{{")):
        return True
    return value.lower() in PLACEHOLDER_VALUES


def is_sensitive_name(name: str) -> bool:
    if name in SENSITIVE_EXACT:
        return True
    if name.isupper() and any(name.endswith(suffix) for suffix in SENSITIVE_SUFFIXES):
        return True
    return name.lower() in LOWERCASE_CONFIG_KEYS


def _sensitive_assignment(line: str) -> bool:
    match = ASSIGNMENT_RE.match(line)
    if match:
        name, separator, raw_value = match.groups()
        # Python/Go typed declarations: `api_key: str = ""` -> evaluate RHS only.
        if separator == ":":
            typed = re.match(r"^[A-Za-z_][A-Za-z0-9_\[\]|, ]*\s+=\s*(.*)$", raw_value)
            if typed:
                raw_value = typed.group(1)
        if name.isupper() and not name.startswith("_"):
            sensitive = name in SENSITIVE_EXACT or any(
                name.endswith(suffix) for suffix in SENSITIVE_SUFFIXES
            )
        else:
            sensitive = separator == ":" and name.lower() in LOWERCASE_CONFIG_KEYS
        if sensitive:
            value = _unquote(raw_value)
            if len(value) >= 8 and not is_placeholder(value):
                return True
    inline = INLINE_SENSITIVE_RE.search(line)
    if inline:
        value = _unquote(inline.group(1))
        if len(value) >= 8 and not is_placeholder(value):
            return True
    return False


def scan_line(line: str) -> list[str]:
    rules = [name for name, pattern in PATTERNS if pattern.search(line)]
    if _sensitive_assignment(line):
        rules.append("sensitive-env-assignment")
    return rules


def forbidden_filename(path: str) -> bool:
    name = Path(path).name
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    if name in {"id_rsa", "id_ed25519", "id_ecdsa"}:
        return True
    return name.lower().endswith(FORBIDDEN_SUFFIXES)


def scan_bytes(path: str, data: bytes) -> list[str]:
    findings: list[str] = []
    if forbidden_filename(path):
        findings.append(f"{path}: forbidden-secret-file")
    if b"\x00" in data:
        return findings
    text = data.decode("utf-8", "ignore")
    for number, line in enumerate(text.splitlines(), 1):
        for rule in scan_line(line):
            # Go tests use struct fields named `token` and fake env assignments;
            # pattern rules still apply, but the lowercase config-key heuristic
            # is not meaningful for Go test source.
            if path.endswith("_test.go") and rule == "sensitive-env-assignment":
                continue
            findings.append(f"{path}:{number}: {rule}")
    return findings


def _git(args: list[str]) -> bytes:
    return subprocess.run(
        ["git", *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ).stdout


def scan_staged() -> list[str]:
    names = _git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]).split(b"\x00")
    findings: list[str] = []
    for raw_name in names:
        if not raw_name:
            continue
        path = raw_name.decode("utf-8", "surrogateescape")
        data = _git(["show", f":{path}"])
        findings.extend(scan_bytes(path, data))
    return findings


def scan_tracked() -> list[str]:
    names = _git(["ls-files", "-z"]).split(b"\x00")
    findings: list[str] = []
    for raw_name in names:
        if not raw_name:
            continue
        path = raw_name.decode("utf-8", "surrogateescape")
        p = Path(path)
        if p.is_file():
            findings.extend(scan_bytes(path, p.read_bytes()))
    return findings


def scan_paths(paths: list[str]) -> list[str]:
    findings: list[str] = []
    for item in paths:
        p = Path(item)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and ".git" not in child.parts:
                    findings.extend(scan_bytes(str(child), child.read_bytes()))
        elif p.is_file():
            findings.extend(scan_bytes(str(p), p.read_bytes()))
        else:
            findings.append(f"{item}: missing-path")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan for secrets without printing values")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="scan git staged files")
    mode.add_argument("--tracked", action="store_true", help="scan git tracked files")
    mode.add_argument("--stdin", action="store_true", help="scan text from stdin")
    parser.add_argument("paths", nargs="*", help="files or directories to scan")
    args = parser.parse_args(argv)

    if args.staged:
        findings = scan_staged()
    elif args.tracked:
        findings = scan_tracked()
    elif args.stdin:
        findings = scan_bytes("stdin", sys.stdin.buffer.read())
    elif args.paths:
        findings = scan_paths(args.paths)
    else:
        parser.error("provide --staged, --tracked, --stdin, or paths")
    for finding in findings:
        print(finding)
    if findings:
        print(f"secret scan: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
