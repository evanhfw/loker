import hashlib
from datetime import UTC, datetime

import httpx
import pytest

from loker_ai.cv_storage import R2CvStore
from loker_ai.metrics import Metrics
from loker_ai.object_storage import (
    MAX_OBJECT_BYTES,
    DisabledObjectStorage,
    MemoryObjectStorage,
    R2Config,
    R2ObjectStorage,
    StorageAccessError,
    StorageNotFoundError,
    StorageValidationError,
    build_object_key,
    load_r2_config,
    open_object_storage,
    presign_url,
    signed_url_ttl_seconds,
    validate_owned_key,
    validate_upload,
)

USER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
OBJ = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _cfg(**overrides):
    values = {
        "endpoint": "https://account.r2.cloudflarestorage.com",
        "bucket": "loker-cvs",
        "access_key": "testkey",
        "secret_key": "testsecret",
        "signed_url_ttl_seconds": 300,
    }
    values.update(overrides)
    return R2Config(**values)


def test_object_key_scheme_and_upload_validation():
    key = build_object_key("cvs", USER, OBJ, "application/pdf")
    assert key == f"cvs/{USER}/{OBJ}.pdf"
    assert validate_owned_key("cvs", USER, key) == key
    with pytest.raises(StorageValidationError) as exc:
        validate_owned_key("cvs", OTHER, key)
    assert exc.value.code == "object_key_not_owned"
    with pytest.raises(StorageValidationError):
        validate_owned_key("exports", USER, key)
    with pytest.raises(StorageValidationError):
        validate_owned_key("cvs", USER, f"cvs/{USER}/../escape.pdf")
    with pytest.raises(StorageValidationError):
        build_object_key("cvs", "not-a-uuid", OBJ, "application/pdf")

    assert validate_upload("cvs", "application/pdf; charset=binary", 10) == "application/pdf"
    assert validate_upload("exports", "application/zip", 10) == "application/zip"
    for kind, content_type, size in (
        ("cvs", "text/plain", 10),
        ("cvs", "application/pdf", 0),
        ("cvs", "application/pdf", MAX_OBJECT_BYTES["cvs"] + 1),
        ("unknown", "application/pdf", 10),
    ):
        with pytest.raises(StorageValidationError):
            validate_upload(kind, content_type, size)


def test_presign_url_is_short_lived_and_does_not_leak_secret():
    moment = datetime(2026, 12, 19, 10, 11, 12, tzinfo=UTC)
    url = f"https://account.r2.cloudflarestorage.com/loker-cvs/cvs/{USER}/{OBJ}.pdf"
    first = presign_url(
        "PUT",
        url,
        access_key="testkey",
        secret_key="testsecret",
        expires=300,
        headers={"Content-Type": "application/pdf", "If-None-Match": "*"},
        now=moment,
    )
    second = presign_url(
        "PUT",
        url,
        access_key="testkey",
        secret_key="testsecret",
        expires=300,
        headers={"Content-Type": "application/pdf", "If-None-Match": "*"},
        now=moment,
    )
    assert first == second
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in first
    assert "X-Amz-Expires=300" in first
    assert "X-Amz-Signature=" in first
    assert "content-type%3Bhost%3Bif-none-match" in first
    assert "testsecret" not in first
    assert presign_url(
        "PUT",
        url,
        access_key="testkey",
        secret_key="testsecret",
        expires=301,
        headers={"Content-Type": "application/pdf", "If-None-Match": "*"},
        now=moment,
    ) != first


def test_config_mode_defaults_safe_and_ttl_clamped():
    cfg = load_r2_config(
        {
            "R2_ACCOUNT_ID": "acct123",
            "R2_BUCKET_CVS": "loker-cvs",
            "R2_ACCESS_KEY_ID": "key",
            "R2_SECRET_ACCESS_KEY": "secret",
            "R2_SIGNED_URL_TTL_SECONDS": "99999",
        }
    )
    assert cfg.mode == "test"
    assert cfg.endpoint == "https://acct123.r2.cloudflarestorage.com"
    assert cfg.configured is True
    assert cfg.signed_url_ttl_seconds == 900
    assert signed_url_ttl_seconds({"R2_SIGNED_URL_TTL_SECONDS": "1"}) == 30
    assert signed_url_ttl_seconds({"R2_SIGNED_URL_TTL_SECONDS": "bad"}) == 300


def test_presign_put_and_get_validate_ownership_and_ttl():
    store = R2ObjectStorage(_cfg(), transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    key = f"cvs/{USER}/{OBJ}.pdf"
    put = store.presign_put(
        key,
        content_type="application/pdf",
        size_bytes=100,
        owner_user_id=USER,
        kind="cvs",
    )
    assert put.method == "PUT"
    assert put.expires_in == 300
    assert put.headers == {"Content-Type": "application/pdf", "If-None-Match": "*"}
    assert "X-Amz-Signature=" in put.url and "testsecret" not in put.url
    assert "X-Amz-SignedHeaders=content-type%3Bhost%3Bif-none-match" in put.url
    get = store.presign_get(key, owner_user_id=USER, kind="cvs", ttl_seconds=9000)
    assert get.method == "GET" and get.expires_in == 900
    with pytest.raises(StorageValidationError) as exc:
        store.presign_get(key, owner_user_id=OTHER, kind="cvs")
    assert exc.value.code == "object_key_not_owned"
    with pytest.raises(StorageValidationError):
        store.presign_put(
            key, content_type="text/plain", size_bytes=10, owner_user_id=USER, kind="cvs"
        )
    with pytest.raises(StorageValidationError):
        store.presign_put(
            key,
            content_type="application/pdf",
            size_bytes=MAX_OBJECT_BYTES["cvs"] + 1,
            owner_user_id=USER,
            kind="cvs",
        )
    store.close()


def test_memory_and_disabled_modes_never_use_network():
    metrics = Metrics("loker-worker", "test")
    memory = open_object_storage(
        {
            "R2_STORAGE_MODE": "test",
            "R2_BUCKET_CVS": "loker-cvs",
            "R2_BUCKET_EXPORTS": "loker-exports",
        },
        metrics=metrics,
    )
    assert isinstance(memory, MemoryObjectStorage)
    key = f"cvs/{USER}/{OBJ}.pdf"
    memory.put(key, b"%PDF-1.4 sample", content_type="application/pdf", kind="cvs")
    assert memory.fetch(key) == b"%PDF-1.4 sample"
    assert [item.key for item in memory.list_objects("cvs/")] == [key]
    with pytest.raises(StorageValidationError):
        memory.put(key, b"%PDF", content_type="text/plain", kind="cvs")
    memory.delete(key)
    with pytest.raises(StorageNotFoundError):
        memory.fetch(key)
    value = metrics.registry.get_sample_value(
        "loker_storage_errors_total",
        {"service": "loker-worker", "env": "test", "operation": "fetch", "code": "object_not_found"},
    )
    assert value == 1.0

    disabled = open_object_storage({"R2_STORAGE_MODE": "disabled"}, metrics=metrics)
    assert isinstance(disabled, DisabledObjectStorage)
    with pytest.raises(StorageAccessError) as exc:
        disabled.fetch(key)
    assert exc.value.code == "storage_disabled"
    assert disabled.list_objects("cvs/") == []


def test_factory_live_and_from_env_respect_mode():
    env = {
        "R2_STORAGE_MODE": "live",
        "R2_ENDPOINT": "https://account.r2.cloudflarestorage.com",
        "R2_BUCKET_CVS": "loker-cvs",
        "R2_ACCESS_KEY_ID": "key",
        "R2_SECRET_ACCESS_KEY": "secret",
    }
    live = open_object_storage(env, transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert isinstance(live, R2ObjectStorage)
    live.close()
    default_store = R2CvStore.from_env(env | {"R2_STORAGE_MODE": ""})
    assert isinstance(default_store, MemoryObjectStorage)
    cvs_store = R2CvStore.from_env(env)
    assert isinstance(cvs_store, R2CvStore)
    cvs_store.close()


def test_live_list_and_error_metrics():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and "list-type" in request.url.params:
            return httpx.Response(
                200,
                content=(
                    b"<ListBucketResult><IsTruncated>false</IsTruncated>"
                    b"<Contents><Key>cvs/one.pdf</Key><Size>12</Size>"
                    b"<LastModified>2026-12-19T10:00:00Z</LastModified></Contents>"
                    b"</ListBucketResult>"
                ),
            )
        if request.url.path.endswith("/missing.pdf"):
            return httpx.Response(404)
        return httpx.Response(500)

    metrics = Metrics("loker-worker", "test")
    store = R2ObjectStorage(
        _cfg(),
        transport=httpx.MockTransport(handler),
        metrics=metrics,
        now_fn=lambda: datetime(2026, 12, 19, 10, 11, 12, tzinfo=UTC),
    )
    items = store.list_objects("cvs/")
    assert [item.key for item in items] == ["cvs/one.pdf"]
    assert requests[0].url.params["list-type"] == "2"
    with pytest.raises(StorageNotFoundError):
        store.fetch(f"cvs/{USER}/missing.pdf")
    with pytest.raises(Exception):
        store.fetch(f"cvs/{USER}/down.pdf")
    value = metrics.registry.get_sample_value(
        "loker_storage_errors_total",
        {"service": "loker-worker", "env": "test", "operation": "fetch", "code": "object_not_found"},
    )
    assert value == 1.0
    store.close()


def test_live_put_file_streams_with_sha256_and_content_length(tmp_path):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    store = R2ObjectStorage(_cfg(bucket="loker-backups"), transport=httpx.MockTransport(handler))
    path = tmp_path / "dump.age"
    path.write_bytes(b"encrypted-backup-bytes")
    size = store.put_file(
        "backups/pg-shared/staging/loker_app/20261220T033000Z.dump.age",
        path,
        content_type="application/octet-stream",
        kind="backups",
    )
    assert size == len(b"encrypted-backup-bytes")
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "PUT"
    assert (
        request.headers["x-amz-content-sha256"]
        == hashlib.sha256(b"encrypted-backup-bytes").hexdigest()
    )
    assert request.headers["content-type"] == "application/octet-stream"
    assert request.headers["content-length"] == str(size)
    store.close()
