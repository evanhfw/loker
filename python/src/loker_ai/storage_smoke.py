"""Staging-only private R2 smoke test with synthetic sample files.

Verifies presigned PUT, private unsigned access denial, short-lived presigned
GET download, signature tamper denial, owner-key enforcement, and delete.
Never prints object keys, signed URLs, bytes, or credentials.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import httpx

from .config import normalize_env
from .cv_smoke import build_sample_pdf
from .object_storage import (
    CVStorageError,
    MAX_SIGNED_URL_TTL_SECONDS,
    R2Config,
    R2ObjectStorage,
    StorageValidationError,
    build_object_key,
    load_r2_config,
    open_object_storage,
)


def _tamper_signature(url: str) -> str:
    split = urlsplit(url)
    pairs = parse_qsl(split.query, keep_blank_values=True)
    changed = []
    for key, value in pairs:
        if key == "X-Amz-Signature":
            value = "0" * 64
        changed.append((key, value))
    query = "&".join(f"{key}={value}" for key, value in changed)
    return urlunsplit((split.scheme, split.netloc, split.path, query, ""))


def _object_endpoint_url(cfg: R2Config, key: str) -> str:
    from urllib.parse import quote

    return f"{cfg.endpoint.rstrip('/')}/{quote(cfg.bucket, safe='-_.~')}/{quote(key, safe='/-_.~')}"


def run_storage_smoke(
    *,
    r2: R2ObjectStorage,
    user_id: str | None = None,
    http_client: httpx.Client | None = None,
    ttl_seconds: int = 120,
) -> dict[str, Any]:
    owner = user_id or str(uuid.uuid4())
    other_user = str(uuid.uuid4())
    object_id = str(uuid.uuid4())
    sample = build_sample_pdf()
    sha256 = hashlib.sha256(sample).hexdigest()
    key = build_object_key("cvs", owner, object_id, "application/pdf")
    client = http_client or httpx.Client(timeout=15.0, follow_redirects=False)
    owns_client = http_client is None
    summary: dict[str, Any] = {"ok": False}
    uploaded = False
    try:
        put_req = r2.presign_put(
            key,
            content_type="application/pdf",
            size_bytes=len(sample),
            owner_user_id=owner,
            kind="cvs",
            ttl_seconds=ttl_seconds,
        )
        if put_req.expires_in > MAX_SIGNED_URL_TTL_SECONDS:
            raise RuntimeError("signed URL TTL is not short-lived")
        upload = client.put(put_req.url, headers=put_req.headers, content=sample)
        if upload.status_code not in {200, 201, 204}:
            raise RuntimeError(f"upload_failed_status_{upload.status_code}")
        uploaded = True

        # Unsigned/private object access must be rejected.
        private_probe = client.get(_object_endpoint_url(r2.config, key))
        unsigned_denied = private_probe.status_code in {400, 401, 403}
        if not unsigned_denied:
            raise RuntimeError(f"unsigned_access_not_denied_{private_probe.status_code}")

        get_req = r2.presign_get(key, owner_user_id=owner, kind="cvs", ttl_seconds=ttl_seconds)
        download = client.get(get_req.url)
        if download.status_code != 200 or download.content != sample:
            raise RuntimeError("download_failed")
        downloaded = True

        tampered = client.get(_tamper_signature(get_req.url))
        tamper_denied = tampered.status_code in {400, 401, 403}
        if not tamper_denied:
            raise RuntimeError(f"tampered_signature_not_denied_{tampered.status_code}")

        ownership_enforced = False
        try:
            r2.presign_get(key, owner_user_id=other_user, kind="cvs")
        except StorageValidationError:
            ownership_enforced = True
        if not ownership_enforced:
            raise RuntimeError("cross_user_presign_allowed")

        r2.delete(key)
        after_delete = client.get(get_req.url)
        deleted = after_delete.status_code == 404
        if not deleted:
            raise RuntimeError(f"delete_not_visible_{after_delete.status_code}")
        uploaded = False

        summary = {
            "ok": True,
            "mode": r2.config.mode,
            "sample_bytes": len(sample),
            "sample_sha256": sha256,
            "signed_url_ttl_seconds": put_req.expires_in,
            "uploaded": True,
            "downloaded": downloaded,
            "unsigned_access_denied": unsigned_denied,
            "tampered_signature_denied": tamper_denied,
            "ownership_enforced": ownership_enforced,
            "deleted": deleted,
        }
        return summary
    finally:
        if uploaded:
            try:
                r2.delete(key)
            except CVStorageError:
                pass
        if owns_client:
            client.close()


def _require_staging(env: Mapping[str, str]) -> None:
    if normalize_env(env.get("APP_ENV")) != "staging":
        raise RuntimeError("refusing to run: APP_ENV must be staging")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-staging", action="store_true")
    parser.add_argument("--ttl-seconds", type=int, default=120)
    args = parser.parse_args(argv)
    env = os.environ
    try:
        _require_staging(env)
        if not args.confirm_staging:
            raise RuntimeError("refusing to run without --confirm-staging")
        if (env.get("R2_STORAGE_MODE") or "").strip().lower() != "live":
            raise RuntimeError("R2_STORAGE_MODE must be live for staging smoke")
        cfg = load_r2_config(env)
        if not cfg.configured:
            raise RuntimeError("R2 configuration is incomplete")
        storage = open_object_storage(config=cfg)
        if not isinstance(storage, R2ObjectStorage):
            raise RuntimeError("live R2 storage was not constructed")
        try:
            summary = run_storage_smoke(
                r2=storage,
                ttl_seconds=max(30, min(args.ttl_seconds, MAX_SIGNED_URL_TTL_SECONDS)),
            )
        finally:
            storage.close()
        print(json.dumps(summary, indent=2))
        return 0 if summary.get("ok") else 1
    except Exception as exc:  # noqa: BLE001 - never print URLs/keys/credentials
        print(json.dumps({"ok": False, "error_type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
