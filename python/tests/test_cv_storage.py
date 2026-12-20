import hashlib
from datetime import UTC, datetime

import httpx
import pytest

from loker_ai.cv_parser import FileTooLargeError
from loker_ai.cv_storage import (
    R2Config,
    R2CvStore,
    StorageAccessError,
    StorageNotFoundError,
    StorageUnavailableError,
    load_r2_config,
    sigv4_headers,
)


def _config(**overrides):
    values = {
        "endpoint": "https://account.r2.cloudflarestorage.com",
        "bucket": "loker-cvs",
        "access_key": "test-access-key",
        "secret_key": "test-secret-key",
    }
    values.update(overrides)
    return R2Config(**values)


def test_sigv4_headers_are_deterministic_and_do_not_expose_secret():
    moment = datetime(2026, 12, 19, 10, 11, 12, tzinfo=UTC)
    url = "https://account.r2.cloudflarestorage.com/loker-cvs/cvs/user-1/file.pdf"
    first = sigv4_headers(
        "GET",
        url,
        access_key="AKIDEXAMPLE",
        secret_key="super-secret-value",
        region="auto",
        now=moment,
    )
    second = sigv4_headers(
        "GET",
        url,
        access_key="AKIDEXAMPLE",
        secret_key="super-secret-value",
        region="auto",
        now=moment,
    )
    assert first == second
    assert first["x-amz-date"] == "20261219T101112Z"
    assert first["x-amz-content-sha256"] == hashlib.sha256(b"").hexdigest()
    assert first["Authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261219/auto/s3/aws4_request, "
    )
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in first["Authorization"]
    assert "super-secret-value" not in first["Authorization"]
    assert all("super-secret-value" not in value for value in first.values())


def test_load_r2_config_builds_endpoint_from_account_id():
    cfg = load_r2_config(
        {
            "R2_ACCOUNT_ID": "acct123",
            "R2_BUCKET_CVS": "bucket",
            "R2_ACCESS_KEY_ID": "key",
            "R2_SECRET_ACCESS_KEY": "secret",
        }
    )
    assert cfg.endpoint == "https://acct123.r2.cloudflarestorage.com"
    assert cfg.configured is True
    assert load_r2_config({}).configured is False


def test_r2_store_fetches_by_object_key_with_signed_request():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"%PDF-1.4 sample")

    store = R2CvStore(_config(), transport=httpx.MockTransport(handler))
    assert store.fetch("cvs/user-1/file name.pdf") == b"%PDF-1.4 sample"
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/loker-cvs/cvs/user-1/file name.pdf"
    assert request.url.raw_path == b"/loker-cvs/cvs/user-1/file%20name.pdf"
    assert request.headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
    assert request.headers["x-amz-date"]
    assert "test-secret-key" not in str(request.headers)
    store.close()


def test_r2_store_maps_status_errors_and_size_limit():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/missing.pdf"):
            return httpx.Response(404)
        if request.url.path.endswith("/forbidden.pdf"):
            return httpx.Response(403)
        if request.url.path.endswith("/down.pdf"):
            return httpx.Response(503)
        if request.url.path.endswith("/large.pdf"):
            return httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))
        return httpx.Response(418)

    store = R2CvStore(_config(), transport=httpx.MockTransport(handler))
    with pytest.raises(StorageNotFoundError):
        store.fetch("cvs/missing.pdf")
    with pytest.raises(StorageAccessError):
        store.fetch("cvs/forbidden.pdf")
    with pytest.raises(StorageUnavailableError):
        store.fetch("cvs/down.pdf")
    with pytest.raises(FileTooLargeError):
        store.fetch("cvs/large.pdf")
    with pytest.raises(StorageAccessError):
        store.fetch("../escape.pdf")
    store.close()


def test_r2_store_delete_put_and_unconfigured():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(404 if request.url.path.endswith("/gone.pdf") else 204)
        if request.method == "PUT":
            return httpx.Response(200)
        return httpx.Response(500)

    store = R2CvStore(_config(), transport=httpx.MockTransport(handler))
    store.delete("cvs/doc.pdf")
    store.delete("cvs/gone.pdf")
    store.put("cvs/doc.pdf", b"%PDF-1.4", content_type="application/pdf")
    assert [request.method for request in requests] == ["DELETE", "DELETE", "PUT"]
    put_request = requests[-1]
    assert put_request.headers["x-amz-content-sha256"] == hashlib.sha256(
        b"%PDF-1.4"
    ).hexdigest()
    assert put_request.headers["content-type"] == "application/pdf"
    store.close()

    unconfigured = R2CvStore(R2Config("", "", "", ""))
    with pytest.raises(StorageAccessError) as exc:
        unconfigured.fetch("cvs/doc.pdf")
    assert exc.value.code == "storage_unconfigured"
    unconfigured.close()
