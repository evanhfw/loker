"""Private R2 object storage primitives (SigV4, validation, presigned URLs).

No object bytes or credentials are ever placed in logs, metrics, or traces.
Modes: ``live`` (R2 S3 API), ``test`` (in-memory safe no-op), ``disabled``.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import httpx

from .cv_parser import FileTooLargeError

_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_OBJECT_KEY_RE = re.compile(r"^[^\x00]{1,1024}$")
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_WHITESPACE_RE = re.compile(r"\s+")

DEFAULT_SIGNED_URL_TTL_SECONDS = 300
MIN_SIGNED_URL_TTL_SECONDS = 30
MAX_SIGNED_URL_TTL_SECONDS = 900
DEFAULT_MAX_UPLOAD_BYTES = 2 * 1024 * 1024
DEFAULT_BACKUP_MAX_BYTES = 512 * 1024 * 1024

CV_MIME_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}
EXPORT_MIME_TYPES = {
    **CV_MIME_TYPES,
    "application/zip": ".zip",
    "application/json": ".json",
    "text/plain": ".txt",
}
BACKUP_MIME_TYPES = {
    "application/octet-stream": ".age",
    "application/x-age": ".age",
}

ALLOWED_CONTENT_TYPES: dict[str, dict[str, str]] = {
    "cvs": CV_MIME_TYPES,
    "exports": EXPORT_MIME_TYPES,
    "backups": BACKUP_MIME_TYPES,
}
MAX_OBJECT_BYTES: dict[str, int] = {
    "cvs": DEFAULT_MAX_UPLOAD_BYTES,
    "exports": 10 * 1024 * 1024,
    "backups": DEFAULT_BACKUP_MAX_BYTES,
}

_STORAGE_MODES = {"live", "test", "disabled"}

class CVStorageError(Exception):
    """Safe storage error with a retryability hint (never includes keys/bytes)."""

    code = "storage_error"
    retryable = True

    def __init__(self, code: str | None = None, retryable: bool | None = None):
        if code:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        super().__init__(self.code)

class StorageNotFoundError(CVStorageError):
    code = "object_not_found"
    retryable = False

class StorageAccessError(CVStorageError):
    code = "storage_access_denied"
    retryable = False

class StorageUnavailableError(CVStorageError):
    code = "storage_unavailable"
    retryable = True

class StorageValidationError(CVStorageError):
    code = "invalid_upload"
    retryable = False

def normalize_storage_mode(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value in _STORAGE_MODES:
        return value
    # Fail closed to the in-memory test mode for missing/unknown values.
    return "test"

def signed_url_ttl_seconds(env: Mapping[str, str] | None = None, default: int = 300) -> int:
    source = os.environ if env is None else env
    raw = (source.get("R2_SIGNED_URL_TTL_SECONDS") or "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(MIN_SIGNED_URL_TTL_SECONDS, min(MAX_SIGNED_URL_TTL_SECONDS, value))

def _clamp_ttl(value: int | None, default: int) -> int:
    ttl = default if value is None else value
    return max(MIN_SIGNED_URL_TTL_SECONDS, min(MAX_SIGNED_URL_TTL_SECONDS, int(ttl)))

@dataclass(frozen=True)
class R2Config:
    endpoint: str
    bucket: str
    access_key: str
    secret_key: str
    region: str = "auto"
    timeout_seconds: float = 10.0
    mode: str = "live"
    signed_url_ttl_seconds: int = DEFAULT_SIGNED_URL_TTL_SECONDS

    @property
    def configured(self) -> bool:
        return bool(
            self.endpoint
            and self.bucket
            and self.access_key
            and self.secret_key
        )

@dataclass(frozen=True)
class PresignedRequest:
    url: str
    method: str
    headers: dict[str, str]
    expires_at: datetime
    expires_in: int

    def as_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "method": self.method,
            "headers": dict(self.headers),
            "expires_at": self.expires_at.isoformat().replace("+00:00", "Z"),
            "expires_in": self.expires_in,
        }

@dataclass(frozen=True)
class StoredObject:
    key: str
    size_bytes: int
    last_modified: datetime | None = None

def load_r2_config(
    env: Mapping[str, str] | None = None,
    *,
    bucket_name: str | None = None,
    bucket_env: str = "R2_BUCKET_CVS",
    default_bucket: str = "",
) -> R2Config:
    source = os.environ if env is None else env
    endpoint = (source.get("R2_ENDPOINT") or "").strip()
    if not endpoint:
        account_id = (source.get("R2_ACCOUNT_ID") or "").strip()
        if account_id:
            endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    if bucket_name is None:
        bucket_name = (source.get(bucket_env) or "").strip() or default_bucket
    return R2Config(
        endpoint=endpoint,
        bucket=bucket_name,
        access_key=(source.get("R2_ACCESS_KEY_ID") or "").strip(),
        secret_key=(source.get("R2_SECRET_ACCESS_KEY") or "").strip(),
        mode=normalize_storage_mode(source.get("R2_STORAGE_MODE")),
        signed_url_ttl_seconds=signed_url_ttl_seconds(source),
    )

def load_backup_r2_config(
    env: Mapping[str, str] | None = None,
    *,
    bucket_name: str | None = None,
) -> R2Config:
    source = os.environ if env is None else env
    base = load_r2_config(
        source,
        bucket_name=bucket_name,
        bucket_env="R2_BUCKET_BACKUPS",
        default_bucket="loker-backups",
    )
    return R2Config(
        endpoint=base.endpoint,
        bucket=base.bucket,
        access_key=(source.get("R2_BACKUP_ACCESS_KEY_ID") or "").strip(),
        secret_key=(source.get("R2_BACKUP_SECRET_ACCESS_KEY") or "").strip(),
        mode=base.mode,
        signed_url_ttl_seconds=base.signed_url_ttl_seconds,
    )

def validate_upload(kind: str, content_type: str, size_bytes: int) -> str:
    """Validate kind/content-type/size and return the normalized MIME type."""
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    allowed = ALLOWED_CONTENT_TYPES.get(kind)
    if allowed is None:
        raise StorageValidationError("unsupported_object_kind")
    if normalized not in allowed:
        raise StorageValidationError("unsupported_content_type")
    if size_bytes <= 0:
        raise StorageValidationError("invalid_size")
    if size_bytes > MAX_OBJECT_BYTES[kind]:
        raise StorageValidationError("file_too_large")
    return normalized

def build_object_key(kind: str, user_id: str, object_id: str, content_type: str) -> str:
    """Build ``<kind>/<user_id>/<uuid>.<ext>`` after validating every input."""
    if kind not in ALLOWED_CONTENT_TYPES:
        raise StorageValidationError("unsupported_object_kind")
    try:
        owner = str(uuid.UUID(str(user_id)))
        object_uuid = str(uuid.UUID(str(object_id)))
    except ValueError as exc:
        raise StorageValidationError("invalid_object_ids") from exc
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    ext = ALLOWED_CONTENT_TYPES[kind].get(normalized)
    if not ext:
        raise StorageValidationError("unsupported_content_type")
    return f"{kind}/{owner}/{object_uuid}{ext}"

def validate_owned_key(kind: str, user_id: str, key: str) -> str:
    """Ensure an object key is safe and belongs to ``kind`` + ``user_id``."""
    if kind not in ALLOWED_CONTENT_TYPES:
        raise StorageValidationError("unsupported_object_kind")
    if not key or len(key) > 1024 or not _SAFE_KEY_RE.match(key):
        raise StorageValidationError("invalid_object_key")
    if key.startswith("/") or ".." in key.split("/") or "//" in key:
        raise StorageValidationError("invalid_object_key")
    prefix = f"{kind}/{user_id}/"
    if not key.startswith(prefix) or len(key) == len(prefix):
        raise StorageValidationError("object_key_not_owned")
    return key

def _validate_object_key(key: str) -> str:
    if not key or not _OBJECT_KEY_RE.match(key):
        raise StorageAccessError("invalid_object_key")
    if key.startswith("/") or ".." in key.split("/"):
        raise StorageAccessError("invalid_object_key")
    return key

def _hmac_sha256(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()

def _signing_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    key = ("AWS4" + secret_key).encode("utf-8")
    key = _hmac_sha256(key, date_stamp)
    key = _hmac_sha256(key, region)
    key = _hmac_sha256(key, service)
    return _hmac_sha256(key, "aws4_request")

def _aws_quote(value: str, *, safe: str = "-_.~") -> str:
    return quote(value, safe=safe)

def _canonical_uri(path: str) -> str:
    return quote(unquote(path or "/"), safe="/-_.~")

def _canonical_query(pairs: list[tuple[str, str]]) -> str:
    encoded = sorted(
        (_aws_quote(key), _aws_quote(value)) for key, value in pairs
    )
    return "&".join(f"{key}={value}" for key, value in encoded)

def _canonical_headers(headers: Mapping[str, str]) -> tuple[str, str]:
    normalized = {
        key.strip().lower(): _WHITESPACE_RE.sub(" ", value).strip()
        for key, value in headers.items()
    }
    signed_headers = ";".join(sorted(normalized))
    canonical = "".join(f"{key}:{normalized[key]}\n" for key in sorted(normalized))
    return canonical, signed_headers

def sigv4_headers(
    method: str,
    url: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = "auto",
    service: str = "s3",
    payload_hash: str = _EMPTY_SHA256,
    now: datetime | None = None,
    content_type: str | None = None,
) -> dict[str, str]:
    """Return AWS Signature V4 headers for one R2 S3 API request."""
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = moment.strftime("%Y%m%d")

    split = urlsplit(url)
    canonical_uri = _canonical_uri(split.path)
    query_pairs = parse_qsl(split.query, keep_blank_values=True)
    canonical_query = _canonical_query(query_pairs)
    headers_to_sign = {
        "host": split.netloc,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        headers_to_sign["content-type"] = content_type
    canonical_headers, signed_headers = _canonical_headers(headers_to_sign)
    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    key = _signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    result = {
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        result["Content-Type"] = content_type
    return result

def presign_url(
    method: str,
    url: str,
    *,
    access_key: str,
    secret_key: str,
    region: str = "auto",
    service: str = "s3",
    expires: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
    headers: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> str:
    """Return an AWS Signature V4 presigned URL (UNSIGNED-PAYLOAD)."""
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = moment.strftime("%Y%m%d")
    split = urlsplit(url)
    canonical_uri = _canonical_uri(split.path)
    scope = f"{date_stamp}/{region}/{service}/aws4_request"

    signed_headers_input = {"host": split.netloc}
    for key, value in (headers or {}).items():
        signed_headers_input[key] = value
    canonical_headers, signed_headers = _canonical_headers(signed_headers_input)
    params = parse_qsl(split.query, keep_blank_values=True)
    params.extend(
        [
            ("X-Amz-Algorithm", "AWS4-HMAC-SHA256"),
            ("X-Amz-Credential", f"{access_key}/{scope}"),
            ("X-Amz-Date", amz_date),
            ("X-Amz-Expires", str(expires)),
            ("X-Amz-SignedHeaders", signed_headers),
        ]
    )
    canonical_query = _canonical_query(params)
    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            "UNSIGNED-PAYLOAD",
        ]
    )
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    key = _signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    final_query = _canonical_query([*params, ("X-Amz-Signature", signature)])
    return f"{split.scheme}://{split.netloc}{canonical_uri}?{final_query}"

class ObjectStorage:
    """Common interface implemented by live, in-memory, and disabled stores."""

    config: R2Config

    def fetch(self, key: str, *, max_bytes: int | None = None) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError

    def put(self, key: str, data: bytes, *, content_type: str, kind: str | None = None) -> None:  # pragma: no cover
        raise NotImplementedError

    def delete(self, key: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        size_bytes: int,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:  # pragma: no cover
        raise NotImplementedError

    def presign_get(
        self,
        key: str,
        *,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:  # pragma: no cover
        raise NotImplementedError

    def list_objects(self, prefix: str = "") -> list[StoredObject]:  # pragma: no cover
        raise NotImplementedError

    def close(self) -> None:
        return None

class R2ObjectStorage(ObjectStorage):
    """Live R2 S3 API adapter with SigV4 header signing and presigned URLs."""

    def __init__(
        self,
        config: R2Config,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
        metrics: object | None = None,
    ):
        self.config = config
        self._client = client or httpx.Client(
            timeout=config.timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )
        self._owns_client = client is None
        self._now_fn = now_fn
        self._metrics = metrics

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _record_error(self, operation: str, code: str) -> None:
        if self._metrics is not None and hasattr(self._metrics, "record_storage_error"):
            self._metrics.record_storage_error(operation, code)

    def _now(self) -> datetime:
        value = self._now_fn() if callable(self._now_fn) else datetime.now(UTC)
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _require_configured(self) -> None:
        if not self.config.configured:
            raise StorageAccessError("storage_unconfigured")

    def _validate_key(self, key: str) -> str:
        try:
            return _validate_object_key(key)
        except CVStorageError:
            self._record_error("validate", "invalid_object_key")
            raise

    def _object_url(self, key: str) -> str:
        raw_path = f"/{self.config.bucket}/{key}"
        encoded = quote(raw_path, safe="/-_.~")
        return f"{self.config.endpoint.rstrip('/')}{encoded}"

    def _signed_headers(
        self,
        method: str,
        url: str,
        *,
        payload_hash: str = _EMPTY_SHA256,
        content_type: str | None = None,
    ) -> dict[str, str]:
        now = self._now() if callable(self._now_fn) else None
        return sigv4_headers(
            method,
            url,
            access_key=self.config.access_key,
            secret_key=self.config.secret_key,
            region=self.config.region,
            payload_hash=payload_hash,
            now=now,
            content_type=content_type,
        )

    def fetch(self, key: str, *, max_bytes: int | None = None) -> bytes:
        try:
            self._require_configured()
            key = self._validate_key(key)
            limit = MAX_OBJECT_BYTES["cvs"] if max_bytes is None else max_bytes
            url = self._object_url(key)
            headers = self._signed_headers("GET", url)
            with self._client.stream("GET", url, headers=headers) as response:
                status = response.status_code
                if status == 404:
                    raise StorageNotFoundError()
                if status in {401, 403}:
                    raise StorageAccessError()
                if status == 429 or status >= 500:
                    raise StorageUnavailableError()
                if status >= 400:
                    raise StorageAccessError("storage_request_failed")
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > limit:
                    self._record_error("fetch", "file_too_large")
                    raise FileTooLargeError("file_too_large")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        self._record_error("fetch", "file_too_large")
                        raise FileTooLargeError("file_too_large")
                return bytes(data)
        except CVStorageError as exc:
            self._record_error("fetch", exc.code)
            raise
        except FileTooLargeError:
            raise
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            self._record_error("fetch", "storage_unavailable")
            raise StorageUnavailableError() from exc

    def delete(self, key: str) -> None:
        try:
            self._require_configured()
            key = self._validate_key(key)
            url = self._object_url(key)
            headers = self._signed_headers("DELETE", url)
            try:
                response = self._client.delete(url, headers=headers)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise StorageUnavailableError() from exc
            if response.status_code in {200, 202, 204, 404}:
                return
            if response.status_code in {401, 403}:
                raise StorageAccessError()
            if response.status_code == 429 or response.status_code >= 500:
                raise StorageUnavailableError()
            raise StorageAccessError("storage_request_failed")
        except CVStorageError as exc:
            self._record_error("delete", exc.code)
            raise

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        kind: str | None = None,
    ) -> None:
        try:
            self._require_configured()
            key = self._validate_key(key)
            if kind is not None:
                content_type = validate_upload(kind, content_type, len(data))
            else:
                normalized = (content_type or "").strip().lower()
                known_types = {mime for values in ALLOWED_CONTENT_TYPES.values() for mime in values}
                if normalized not in known_types:
                    raise StorageValidationError("unsupported_content_type")
                if len(data) > max(MAX_OBJECT_BYTES.values()):
                    raise StorageValidationError("file_too_large")
                content_type = normalized
            url = self._object_url(key)
            payload_hash = hashlib.sha256(data).hexdigest()
            headers = self._signed_headers(
                "PUT",
                url,
                payload_hash=payload_hash,
                content_type=content_type,
            )
            try:
                response = self._client.put(url, content=data, headers=headers)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise StorageUnavailableError() from exc
            if response.status_code in {200, 201, 204}:
                return
            if response.status_code in {401, 403}:
                raise StorageAccessError()
            if response.status_code == 429 or response.status_code >= 500:
                raise StorageUnavailableError()
            raise StorageAccessError("storage_request_failed")
        except CVStorageError as exc:
            self._record_error("put", exc.code)
            raise

    def put_file(
        self,
        key: str,
        path: Path | str,
        *,
        content_type: str,
        kind: str | None = None,
    ) -> int:
        """Upload a file using streaming and return its size in bytes."""
        try:
            self._require_configured()
            key = self._validate_key(key)
            file_path = Path(path)
            size = file_path.stat().st_size
            if kind is not None:
                content_type = validate_upload(kind, content_type, size)
            digest = hashlib.sha256()
            with file_path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            url = self._object_url(key)
            payload_hash = digest.hexdigest()
            headers = self._signed_headers(
                "PUT",
                url,
                payload_hash=payload_hash,
                content_type=content_type,
            )
            headers["Content-Length"] = str(size)
            try:
                with file_path.open("rb") as handle:
                    response = self._client.put(url, content=handle, headers=headers)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise StorageUnavailableError() from exc
            if response.status_code in {200, 201, 204}:
                return size
            if response.status_code in {401, 403}:
                raise StorageAccessError()
            if response.status_code == 429 or response.status_code >= 500:
                raise StorageUnavailableError()
            raise StorageAccessError("storage_request_failed")
        except CVStorageError as exc:
            self._record_error("put", exc.code)
            raise

    def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        size_bytes: int,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        try:
            self._require_configured()
            key = self._validate_key(key)
            if kind is None:
                kind = "cvs"
            if owner_user_id is not None:
                key = validate_owned_key(kind, owner_user_id, key)
            normalized = validate_upload(kind, content_type, size_bytes)
            headers = {"Content-Type": normalized, "If-None-Match": "*"}
            ttl = _clamp_ttl(ttl_seconds, self.config.signed_url_ttl_seconds)
            now = self._now()
            url = presign_url(
                "PUT",
                self._object_url(key),
                access_key=self.config.access_key,
                secret_key=self.config.secret_key,
                region=self.config.region,
                expires=ttl,
                headers=headers,
                now=now,
            )
            return PresignedRequest(
                url=url,
                method="PUT",
                headers=headers,
                expires_at=now + timedelta(seconds=ttl),
                expires_in=ttl,
            )
        except CVStorageError as exc:
            self._record_error("presign_put", exc.code)
            raise

    def presign_get(
        self,
        key: str,
        *,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        try:
            self._require_configured()
            key = self._validate_key(key)
            if kind is None:
                kind = "cvs"
            if owner_user_id is not None:
                key = validate_owned_key(kind, owner_user_id, key)
            ttl = _clamp_ttl(ttl_seconds, self.config.signed_url_ttl_seconds)
            now = self._now()
            url = presign_url(
                "GET",
                self._object_url(key),
                access_key=self.config.access_key,
                secret_key=self.config.secret_key,
                region=self.config.region,
                expires=ttl,
                now=now,
            )
            return PresignedRequest(
                url=url,
                method="GET",
                headers={},
                expires_at=now + timedelta(seconds=ttl),
                expires_in=ttl,
            )
        except CVStorageError as exc:
            self._record_error("presign_get", exc.code)
            raise

    def _list_page(
        self, bucket: str, *, prefix: str, continuation_token: str | None
    ) -> tuple[list[StoredObject], str | None]:
        import xml.etree.ElementTree as ET

        self._require_configured()
        params = [("list-type", "2"), ("max-keys", "1000")]
        if prefix:
            params.append(("prefix", prefix))
        if continuation_token:
            params.append(("continuation-token", continuation_token))
        query = urlencode(params, quote_via=quote, safe="-_.~")
        url = f"{self.config.endpoint.rstrip('/')}/{quote(bucket, safe='-_.~')}?{query}"
        now = self._now()
        headers = sigv4_headers(
            "GET",
            url,
            access_key=self.config.access_key,
            secret_key=self.config.secret_key,
            region=self.config.region,
            now=now,
        )
        try:
            response = self._client.get(url, headers=headers)
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            raise StorageUnavailableError() from exc
        if response.status_code in {401, 403}:
            raise StorageAccessError()
        if response.status_code == 429 or response.status_code >= 500:
            raise StorageUnavailableError()
        if response.status_code >= 400:
            raise StorageAccessError("storage_request_failed")
        root = ET.fromstring(response.content)
        namespace = ""
        if root.tag.startswith("{"):
            namespace = root.tag.split("}", 1)[0] + "}"
        objects: list[StoredObject] = []
        for item in root.findall(f"{namespace}Contents"):
            key = item.findtext(f"{namespace}Key") or ""
            size_text = item.findtext(f"{namespace}Size") or "0"
            modified_text = item.findtext(f"{namespace}LastModified") or ""
            modified: datetime | None = None
            if modified_text:
                try:
                    modified = datetime.fromisoformat(modified_text.replace("Z", "+00:00"))
                except ValueError:
                    modified = None
            if key:
                objects.append(
                    StoredObject(key=key, size_bytes=int(size_text or 0), last_modified=modified)
                )
        truncated = (root.findtext(f"{namespace}IsTruncated") or "").lower() == "true"
        token = root.findtext(f"{namespace}NextContinuationToken") if truncated else None
        return objects, token

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        try:
            self._require_configured()
            out: list[StoredObject] = []
            continuation: str | None = None
            while True:
                page, continuation = self._list_page(
                    self.config.bucket, prefix=prefix, continuation_token=continuation
                )
                out.extend(page)
                if not continuation:
                    return out
        except CVStorageError as exc:
            self._record_error("list", exc.code)
            raise

class MemoryObjectStorage(ObjectStorage):
    """In-memory storage for test mode and unit tests (no network I/O)."""

    def __init__(
        self,
        config: R2Config,
        *,
        metrics: object | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self._metrics = metrics
        self._now_fn = now_fn
        self._objects: dict[str, tuple[bytes, str, datetime]] = {}
        self._lock = threading.Lock()

    def _record_error(self, operation: str, code: str) -> None:
        if self._metrics is not None and hasattr(self._metrics, "record_storage_error"):
            self._metrics.record_storage_error(operation, code)

    def _now(self) -> datetime:
        value = self._now_fn() if callable(self._now_fn) else datetime.now(UTC)
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def fetch(self, key: str, *, max_bytes: int | None = None) -> bytes:
        try:
            _validate_object_key(key)
            limit = MAX_OBJECT_BYTES["cvs"] if max_bytes is None else max_bytes
            with self._lock:
                entry = self._objects.get(key)
            if entry is None:
                raise StorageNotFoundError()
            data = entry[0]
            if len(data) > limit:
                raise StorageValidationError("file_too_large")
            return data
        except CVStorageError as exc:
            self._record_error("fetch", exc.code)
            raise

    def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        kind: str | None = None,
    ) -> None:
        try:
            _validate_object_key(key)
            if kind is not None:
                content_type = validate_upload(kind, content_type, len(data))
            else:
                normalized = (content_type or "").strip().lower()
                known_types = {
                    mime for values in ALLOWED_CONTENT_TYPES.values() for mime in values
                }
                if normalized not in known_types:
                    raise StorageValidationError("unsupported_content_type")
                if len(data) > max(MAX_OBJECT_BYTES.values()):
                    raise StorageValidationError("file_too_large")
                content_type = normalized
            with self._lock:
                self._objects[key] = (bytes(data), content_type, self._now())
        except CVStorageError as exc:
            self._record_error("put", exc.code)
            raise

    def put_file(
        self,
        key: str,
        path: Path | str,
        *,
        content_type: str,
        kind: str | None = None,
    ) -> int:
        data = Path(path).read_bytes()
        self.put(key, data, content_type=content_type, kind=kind)
        return len(data)

    def delete(self, key: str) -> None:
        try:
            _validate_object_key(key)
            with self._lock:
                self._objects.pop(key, None)
        except CVStorageError as exc:
            self._record_error("delete", exc.code)
            raise

    def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        size_bytes: int,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        try:
            _validate_object_key(key)
            kind = kind or "cvs"
            if owner_user_id is not None:
                key = validate_owned_key(kind, owner_user_id, key)
            normalized = validate_upload(kind, content_type, size_bytes)
            ttl = _clamp_ttl(ttl_seconds, self.config.signed_url_ttl_seconds)
            now = self._now()
            expires_at = now + timedelta(seconds=ttl)
            return PresignedRequest(
                url=f"memory://{self.config.bucket}/{key}?expires={ttl}",
                method="PUT",
                headers={"Content-Type": normalized, "If-None-Match": "*"},
                expires_at=expires_at,
                expires_in=ttl,
            )
        except CVStorageError as exc:
            self._record_error("presign_put", exc.code)
            raise

    def presign_get(
        self,
        key: str,
        *,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        try:
            _validate_object_key(key)
            kind = kind or "cvs"
            if owner_user_id is not None:
                key = validate_owned_key(kind, owner_user_id, key)
            ttl = _clamp_ttl(ttl_seconds, self.config.signed_url_ttl_seconds)
            now = self._now()
            return PresignedRequest(
                url=f"memory://{self.config.bucket}/{key}?expires={ttl}",
                method="GET",
                headers={},
                expires_at=now + timedelta(seconds=ttl),
                expires_in=ttl,
            )
        except CVStorageError as exc:
            self._record_error("presign_get", exc.code)
            raise

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        with self._lock:
            entries = [
                StoredObject(key=key, size_bytes=len(data), last_modified=modified)
                for key, (data, _ctype, modified) in self._objects.items()
                if key.startswith(prefix)
            ]
        return sorted(entries, key=lambda item: item.key)

    def close(self) -> None:
        return None

class DisabledObjectStorage(ObjectStorage):
    """Explicitly disabled storage; every operation fails closed."""

    def __init__(self, config: R2Config, *, metrics: object | None = None):
        self.config = config
        self._metrics = metrics

    def _fail(self, operation: str) -> None:
        if self._metrics is not None and hasattr(self._metrics, "record_storage_error"):
            self._metrics.record_storage_error(operation, "storage_disabled")
        raise StorageAccessError("storage_disabled")

    def fetch(self, key: str, *, max_bytes: int | None = None) -> bytes:
        self._fail("fetch")
        raise AssertionError("unreachable")

    def put(self, key: str, data: bytes, *, content_type: str, kind: str | None = None) -> None:
        self._fail("put")

    def put_file(
        self, key: str, path: Path | str, *, content_type: str, kind: str | None = None
    ) -> int:
        self._fail("put")
        raise AssertionError("unreachable")

    def delete(self, key: str) -> None:
        self._fail("delete")

    def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        size_bytes: int,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        self._fail("presign_put")
        raise AssertionError("unreachable")

    def presign_get(
        self,
        key: str,
        *,
        owner_user_id: str | None = None,
        kind: str | None = None,
        ttl_seconds: int | None = None,
    ) -> PresignedRequest:
        self._fail("presign_get")
        raise AssertionError("unreachable")

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        return []

def open_object_storage(
    env: Mapping[str, str] | None = None,
    *,
    config: R2Config | None = None,
    transport: httpx.BaseTransport | None = None,
    metrics: object | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> ObjectStorage:
    cfg = config or load_r2_config(env)
    mode = normalize_storage_mode(cfg.mode)
    if mode == "disabled":
        return DisabledObjectStorage(cfg, metrics=metrics)
    if mode == "test":
        return MemoryObjectStorage(cfg, metrics=metrics, now_fn=now_fn)
    return R2ObjectStorage(cfg, transport=transport, metrics=metrics, now_fn=now_fn)
