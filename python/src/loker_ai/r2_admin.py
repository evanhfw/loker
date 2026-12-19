"""Private R2 bucket provisioning/verification for staging/production.

`plan` is offline and prints effective bucket/lifecycle/CORS config (no secrets).
`apply` and `verify` require R2_STORAGE_MODE=live plus host-only R2 credentials.
Buckets are never made public; a bucket policy granting public access fails closed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from xml.sax.saxutils import escape

import httpx

from .object_storage import normalize_storage_mode, sigv4_headers
from .storage_maintenance import DEFAULT_CV_RETENTION_DAYS, DEFAULT_EXPORT_RETENTION_DAYS

DEFAULT_BACKUP_RETENTION_DAYS = 30
_XML_NS = "http://s3.amazonaws.com/doc/2006-03-01/"


class R2AdminError(Exception):
    """Safe provisioning/verification error (never includes credentials)."""

    def __init__(self, code: str, status: int | None = None):
        self.code = code
        self.status = status
        super().__init__(code)


def _days(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 1 else default


def _cors_origins(env: Mapping[str, str]) -> list[str]:
    raw = (env.get("R2_CORS_ORIGINS") or "").strip()
    if not raw:
        raw = (env.get("PUBLIC_APP_ORIGIN") or "https://app.loker.example.com").strip()
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        if not re.match(r"^https?://[A-Za-z0-9._:-]+$", origin):
            raise R2AdminError("invalid_cors_origin")
        if origin not in origins:
            origins.append(origin)
    if not origins:
        raise R2AdminError("missing_cors_origin")
    return origins


@dataclass(frozen=True)
class AdminConfig:
    endpoint: str
    access_key: str
    secret_key: str
    bucket_cvs: str
    bucket_exports: str
    bucket_backups: str
    cors_origins: list[str]
    cv_retention_days: int
    export_retention_days: int
    backup_retention_days: int

    @property
    def buckets(self) -> list[str]:
        return [self.bucket_cvs, self.bucket_exports, self.bucket_backups]

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.access_key and self.secret_key)


def load_admin_config(env: Mapping[str, str] | None = None) -> AdminConfig:
    source = os.environ if env is None else env
    endpoint = (source.get("R2_ENDPOINT") or "").strip()
    if not endpoint:
        account_id = (source.get("R2_ACCOUNT_ID") or "").strip()
        if account_id:
            endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    return AdminConfig(
        endpoint=endpoint,
        access_key=(source.get("R2_ACCESS_KEY_ID") or "").strip(),
        secret_key=(source.get("R2_SECRET_ACCESS_KEY") or "").strip(),
        bucket_cvs=(source.get("R2_BUCKET_CVS") or "loker-cvs").strip(),
        bucket_exports=(source.get("R2_BUCKET_EXPORTS") or "loker-exports").strip(),
        bucket_backups=(source.get("R2_BUCKET_BACKUPS") or "loker-backups").strip(),
        cors_origins=_cors_origins(source),
        cv_retention_days=_days(source, "R2_CV_RETENTION_DAYS", DEFAULT_CV_RETENTION_DAYS),
        export_retention_days=_days(source, "R2_EXPORT_RETENTION_DAYS", DEFAULT_EXPORT_RETENTION_DAYS),
        backup_retention_days=_days(source, "R2_BACKUP_RETENTION_DAYS", DEFAULT_BACKUP_RETENTION_DAYS),
    )


def lifecycle_rules(cfg: AdminConfig) -> list[dict[str, object]]:
    return [
        {
            "id": "expire-cv-raw",
            "prefix": "cvs/",
            "expiration_days": cfg.cv_retention_days,
        },
        {
            "id": "abort-cv-multipart",
            "prefix": "cvs/",
            "abort_incomplete_multipart_days": 1,
        },
        {
            "id": "expire-exports",
            "prefix": "exports/",
            "expiration_days": cfg.export_retention_days,
        },
        {
            "id": "abort-exports-multipart",
            "prefix": "exports/",
            "abort_incomplete_multipart_days": 1,
        },
        {
            "id": "expire-backups",
            "prefix": "backups/",
            "expiration_days": cfg.backup_retention_days,
        },
    ]


def build_lifecycle_xml(cfg: AdminConfig) -> str:
    rules = []
    for rule in lifecycle_rules(cfg):
        parts = [
            f"<ID>{escape(str(rule['id']))}</ID>",
            f"<Filter><Prefix>{escape(str(rule['prefix']))}</Prefix></Filter>",
            "<Status>Enabled</Status>",
        ]
        if "expiration_days" in rule:
            parts.append(f"<Expiration><Days>{int(rule['expiration_days'])}</Days></Expiration>")
        if "abort_incomplete_multipart_days" in rule:
            parts.append(
                "<AbortIncompleteMultipartUpload><DaysAfterInitiation>"
                f"{int(rule['abort_incomplete_multipart_days'])}"
                "</DaysAfterInitiation></AbortIncompleteMultipartUpload>"
            )
        rules.append("<Rule>" + "".join(parts) + "</Rule>")
    return (
        f'<LifecycleConfiguration xmlns="{_XML_NS}">'
        + "".join(rules)
        + "</LifecycleConfiguration>"
    )


def build_cors_xml(cfg: AdminConfig) -> str:
    origins = "".join(f"<AllowedOrigin>{escape(origin)}</AllowedOrigin>" for origin in cfg.cors_origins)
    return (
        f'<CORSConfiguration xmlns="{_XML_NS}">'
        "<CORSRule>"
        f"{origins}"
        "<AllowedMethod>PUT</AllowedMethod>"
        "<AllowedMethod>GET</AllowedMethod>"
        "<AllowedMethod>HEAD</AllowedMethod>"
        "<AllowedHeader>Content-Type</AllowedHeader>"
        "<AllowedHeader>If-None-Match</AllowedHeader>"
        "<ExposeHeader>ETag</ExposeHeader>"
        "<MaxAgeSeconds>300</MaxAgeSeconds>"
        "</CORSRule>"
        "</CORSConfiguration>"
    )


def _strip_namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_lifecycle_rules(body: bytes) -> list[dict[str, object]]:
    root = ET.fromstring(body)
    rules: list[dict[str, object]] = []
    for rule in root:
        if _strip_namespace(rule.tag) != "Rule":
            continue
        entry: dict[str, object] = {}
        for child in rule:
            name = _strip_namespace(child.tag)
            if name == "ID":
                entry["id"] = (child.text or "").strip()
            elif name == "Filter":
                prefix = ""
                for item in child:
                    if _strip_namespace(item.tag) == "Prefix":
                        prefix = (item.text or "").strip()
                entry["prefix"] = prefix
            elif name == "Expiration":
                for item in child:
                    if _strip_namespace(item.tag) == "Days":
                        entry["expiration_days"] = int((item.text or "0").strip() or 0)
            elif name == "AbortIncompleteMultipartUpload":
                for item in child:
                    if _strip_namespace(item.tag) == "DaysAfterInitiation":
                        entry["abort_incomplete_multipart_days"] = int(
                            (item.text or "0").strip() or 0
                        )
        rules.append(entry)
    return rules


def parse_cors_origins(body: bytes) -> list[str]:
    root = ET.fromstring(body)
    origins: list[str] = []
    for rule in root:
        if _strip_namespace(rule.tag) != "CORSRule":
            continue
        for child in rule:
            if _strip_namespace(child.tag) == "AllowedOrigin":
                value = (child.text or "").strip()
                if value and value not in origins:
                    origins.append(value)
    return origins


def policy_is_public(body: bytes) -> bool:
    try:
        document = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return True
    statements = document.get("Statement") if isinstance(document, dict) else None
    if isinstance(statements, dict):
        statements = [statements]
    if not isinstance(statements, list):
        return False
    for statement in statements:
        if not isinstance(statement, dict):
            continue
        if str(statement.get("Effect", "")).lower() != "allow":
            continue
        principal = statement.get("Principal")
        if principal == "*" or (isinstance(principal, dict) and "*" in principal.values()):
            return True
    return False


class R2Admin:
    """Minimal S3-API admin client for CORS/lifecycle/private policy checks."""

    def __init__(
        self,
        cfg: AdminConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self.cfg = cfg
        self._client = httpx.Client(
            timeout=10.0,
            follow_redirects=False,
            transport=transport,
        )
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    def close(self) -> None:
        self._client.close()

    def _url(self, bucket: str, query: str = "") -> str:
        base = f"{self.cfg.endpoint.rstrip('/')}/{bucket}"
        return f"{base}?{query}" if query else base

    def _request(
        self,
        method: str,
        bucket: str,
        *,
        query: str = "",
        body: bytes = b"",
        content_type: str | None = None,
    ) -> httpx.Response:
        if not self.cfg.configured:
            raise R2AdminError("r2_admin_unconfigured")
        url = self._url(bucket, query)
        import hashlib

        payload_hash = hashlib.sha256(body).hexdigest()
        headers = sigv4_headers(
            method,
            url,
            access_key=self.cfg.access_key,
            secret_key=self.cfg.secret_key,
            payload_hash=payload_hash,
            now=self._now_fn(),
            content_type=content_type,
        )
        if body:
            headers["Content-Length"] = str(len(body))
        try:
            return self._client.request(method, url, content=body or None, headers=headers)
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            raise R2AdminError("r2_admin_unavailable") from exc

    @staticmethod
    def _ensure_ok(response: httpx.Response, *, allow_not_found: bool = False) -> None:
        if allow_not_found and response.status_code == 404:
            return
        if response.status_code in {200, 201, 204}:
            return
        if response.status_code in {401, 403}:
            raise R2AdminError("r2_admin_access_denied", response.status_code)
        raise R2AdminError("r2_admin_request_failed", response.status_code)

    def get_policy(self, bucket: str) -> bytes | None:
        response = self._request("GET", bucket, query="policy")
        if response.status_code == 404:
            return None
        self._ensure_ok(response)
        return response.content

    def ensure_private(self, bucket: str) -> None:
        policy = self.get_policy(bucket)
        if policy is not None and policy_is_public(policy):
            raise R2AdminError("public_bucket_policy")

    def put_cors(self, bucket: str) -> None:
        response = self._request(
            "PUT",
            bucket,
            query="cors",
            body=build_cors_xml(self.cfg).encode("utf-8"),
            content_type="application/xml",
        )
        self._ensure_ok(response)

    def get_cors(self, bucket: str) -> list[str]:
        response = self._request("GET", bucket, query="cors")
        self._ensure_ok(response)
        return parse_cors_origins(response.content)

    def put_lifecycle(self, bucket: str) -> None:
        response = self._request(
            "PUT",
            bucket,
            query="lifecycle",
            body=build_lifecycle_xml(self.cfg).encode("utf-8"),
            content_type="application/xml",
        )
        self._ensure_ok(response)

    def get_lifecycle(self, bucket: str) -> list[dict[str, object]]:
        response = self._request("GET", bucket, query="lifecycle")
        self._ensure_ok(response)
        return parse_lifecycle_rules(response.content)

    def apply(self) -> dict[str, object]:
        for bucket in self.cfg.buckets:
            self.ensure_private(bucket)
            self.put_lifecycle(bucket)
        for bucket in (self.cfg.bucket_cvs, self.cfg.bucket_exports):
            self.put_cors(bucket)
        return {
            "ok": True,
            "applied": self.cfg.buckets,
            "cors_buckets": [self.cfg.bucket_cvs, self.cfg.bucket_exports],
            "private": True,
        }

    def verify(self) -> dict[str, object]:
        expected_rules = lifecycle_rules(self.cfg)
        problems: list[str] = []
        for bucket in self.cfg.buckets:
            policy = self.get_policy(bucket)
            if policy is not None and policy_is_public(policy):
                problems.append(f"{bucket}:public_policy")
            actual_rules = self.get_lifecycle(bucket)
            if actual_rules != expected_rules:
                problems.append(f"{bucket}:lifecycle_mismatch")
        for bucket in (self.cfg.bucket_cvs, self.cfg.bucket_exports):
            origins = self.get_cors(bucket)
            if any(origin not in origins for origin in self.cfg.cors_origins):
                problems.append(f"{bucket}:cors_mismatch")
        if problems:
            raise R2AdminError("verification_failed:" + ",".join(problems))
        return {
            "ok": True,
            "buckets": self.cfg.buckets,
            "lifecycle": expected_rules,
            "cors_origins": self.cfg.cors_origins,
            "private": True,
        }


def plan(cfg: AdminConfig) -> dict[str, object]:
    return {
        "ok": True,
        "buckets": {
            "cvs": cfg.bucket_cvs,
            "exports": cfg.bucket_exports,
            "backups": cfg.bucket_backups,
        },
        "private": True,
        "cors_origins": cfg.cors_origins,
        "lifecycle": lifecycle_rules(cfg),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "apply", "verify"))
    args = parser.parse_args(argv)
    env = os.environ
    try:
        cfg = load_admin_config(env)
        if args.command == "plan":
            print(json.dumps(plan(cfg), indent=2))
            return 0
        if normalize_storage_mode(env.get("R2_STORAGE_MODE")) != "live":
            raise R2AdminError("r2_storage_mode_must_be_live")
        admin = R2Admin(cfg)
        try:
            result = admin.apply() if args.command == "apply" else admin.verify()
        finally:
            admin.close()
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - never print credentials
        code = exc.code if isinstance(exc, R2AdminError) else type(exc).__name__
        print(json.dumps({"ok": False, "error": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
