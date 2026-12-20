import hashlib
import json
from urllib.parse import parse_qsl

import httpx
import pytest

from loker_ai.cv_smoke import build_sample_pdf
from loker_ai.object_storage import R2Config, R2ObjectStorage
from loker_ai.storage_smoke import _require_staging, main, run_storage_smoke


def _fake_r2() -> tuple[R2ObjectStorage, dict[str, bytes]]:
    objects: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(parse_qsl(request.url.query.decode()))
        signed = "X-Amz-Signature" in params and request.url.path.endswith((".pdf",))
        key = request.url.path
        if request.method == "PUT":
            if not signed or "X-Amz-Signature" not in params:
                return httpx.Response(403)
            objects[key] = request.content
            return httpx.Response(200)
        if request.method == "GET":
            if not signed or "X-Amz-Signature" not in params:
                return httpx.Response(403)
            # Tampered smoke URL changes signature; emulate rejection for marker.
            if params.get("X-Amz-Signature") == "0" * 64:
                return httpx.Response(403)
            if key not in objects:
                return httpx.Response(404)
            return httpx.Response(200, content=objects[key])
        if request.method == "DELETE":
            objects.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(404)

    cfg = R2Config(
        endpoint="https://account.r2.cloudflarestorage.com",
        bucket="loker-cvs-staging",
        access_key="testkey",
        secret_key="testsecret",
        mode="live",
    )
    return R2ObjectStorage(cfg, transport=httpx.MockTransport(handler)), objects


def test_storage_smoke_verifies_signed_access_and_private_denial():
    store, _objects = _fake_r2()
    try:
        with httpx.Client(transport=store._client._transport) as client:
            summary = run_storage_smoke(r2=store, http_client=client, ttl_seconds=120)
    finally:
        store.close()
    assert summary["ok"] is True
    assert summary["uploaded"] and summary["downloaded"]
    assert summary["unsigned_access_denied"] is True
    assert summary["tampered_signature_denied"] is True
    assert summary["ownership_enforced"] is True
    assert summary["deleted"] is True
    serialized = json.dumps(summary)
    assert "testsecret" not in serialized
    assert "X-Amz-Signature" not in serialized
    assert summary["sample_sha256"] == hashlib.sha256(build_sample_pdf()).hexdigest()


def test_storage_smoke_refuses_non_staging_and_missing_confirmation(monkeypatch, capsys):
    with pytest.raises(RuntimeError):
        _require_staging({"APP_ENV": "production"})
    _require_staging({"APP_ENV": "staging"})
    monkeypatch.setenv("APP_ENV", "production")
    assert main(["--confirm-staging"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    monkeypatch.setenv("APP_ENV", "staging")
    assert main([]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert main(["--confirm-staging"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
