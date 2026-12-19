"""Private R2 object storage adapter for CV bytes (SigV4, no raw bytes in DB/logs)."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import httpx

from .cv_parser import MAX_CV_BYTES, FileTooLargeError

_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_OBJECT_KEY_RE = re.compile(r"^[^\x00]{1,1024}$")
_WHITESPACE_RE = re.compile(r"\s+")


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


@dataclass(frozen=True)
class R2Config:
    endpoint: str
    bucket: str
    access_key: str
    secret_key: str
    region: str = "auto"
    timeout_seconds: float = 10.0

    @property
    def configured(self) -> bool:
        return bool(
            self.endpoint
            and self.bucket
            and self.access_key
            and self.secret_key
        )


def load_r2_config(env: Mapping[str, str] | None = None) -> R2Config:
    source = os.environ if env is None else env
    endpoint = (source.get("R2_ENDPOINT") or "").strip()
    if not endpoint:
        account_id = (source.get("R2_ACCOUNT_ID") or "").strip()
        if account_id:
            endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    return R2Config(
        endpoint=endpoint,
        bucket=(source.get("R2_BUCKET_CVS") or "").strip(),
        access_key=(source.get("R2_ACCESS_KEY_ID") or "").strip(),
        secret_key=(source.get("R2_SECRET_ACCESS_KEY") or "").strip(),
    )


def _hmac_sha256(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    key = ("AWS4" + secret_key).encode("utf-8")
    key = _hmac_sha256(key, date_stamp)
    key = _hmac_sha256(key, region)
    key = _hmac_sha256(key, service)
    return _hmac_sha256(key, "aws4_request")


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
    canonical_uri = quote(unquote(split.path or "/"), safe="/-_.~")
    query_pairs = parse_qsl(split.query, keep_blank_values=True)
    canonical_query = "&".join(
        f"{quote(key, safe='-_.~')}={quote(value, safe='-_.~')}"
        for key, value in sorted(query_pairs)
    )
    headers_to_sign = {
        "host": split.netloc,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        headers_to_sign["content-type"] = content_type
    canonical_headers = "".join(
        f"{key}:{_WHITESPACE_RE.sub(' ', value).strip()}\n"
        for key, value in sorted(headers_to_sign.items())
    )
    signed_headers = ";".join(sorted(headers_to_sign))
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


class R2CvStore:
    """Fetches/deletes private CV objects by object key; never logs bytes/keys."""

    def __init__(
        self,
        config: R2Config,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self._client = client or httpx.Client(
            timeout=config.timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )
        self._owns_client = client is None
        self._now_fn = now_fn

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> R2CvStore:
        return cls(load_r2_config(env), **kwargs)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _require_configured(self) -> None:
        if not self.config.configured:
            raise StorageAccessError("storage_unconfigured")

    def _validate_key(self, key: str) -> str:
        if not key or not _OBJECT_KEY_RE.match(key):
            raise StorageAccessError("invalid_object_key")
        if key.startswith("/") or ".." in key.split("/"):
            raise StorageAccessError("invalid_object_key")
        return key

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
        now = self._now_fn() if callable(self._now_fn) else None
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

    def fetch(self, key: str, *, max_bytes: int = MAX_CV_BYTES) -> bytes:
        self._require_configured()
        key = self._validate_key(key)
        url = self._object_url(key)
        headers = self._signed_headers("GET", url)
        try:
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
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise FileTooLargeError("file_too_large")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise FileTooLargeError("file_too_large")
                return bytes(data)
        except (FileTooLargeError, CVStorageError):
            raise
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            raise StorageUnavailableError() from exc

    def delete(self, key: str) -> None:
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

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        """Upload a fixture/object (used by staging smoke tooling, not DB)."""
        self._require_configured()
        key = self._validate_key(key)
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
