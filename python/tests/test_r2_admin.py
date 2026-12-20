import json
from datetime import UTC, datetime

import httpx
import pytest

from loker_ai.r2_admin import (
    AdminConfig,
    R2Admin,
    R2AdminError,
    build_cors_xml,
    build_lifecycle_xml,
    lifecycle_rules,
    main,
    parse_cors_origins,
    parse_lifecycle_rules,
    policy_is_public,
)


def _cfg(**overrides) -> AdminConfig:
    values = dict(
        endpoint="https://account.r2.cloudflarestorage.com",
        access_key="testkey",
        secret_key="testsecret",
        bucket_cvs="loker-cvs",
        bucket_exports="loker-exports",
        bucket_backups="loker-backups",
        cors_origins=["https://app.loker.example.test"],
        cv_retention_days=30,
        export_retention_days=7,
        backup_retention_days=30,
    )
    values.update(overrides)
    return AdminConfig(**values)


def test_plan_is_offline_and_never_prints_credentials(capsys):
    import os

    old = os.environ.copy()
    try:
        os.environ.clear()
        os.environ.update(
            {
                "R2_ACCOUNT_ID": "acct123",
                "R2_BUCKET_CVS": "loker-cvs-staging",
                "R2_BUCKET_EXPORTS": "loker-exports-staging",
                "R2_BUCKET_BACKUPS": "loker-backups-staging",
                "R2_CORS_ORIGINS": "https://app-staging.loker.example.test",
                "R2_ACCESS_KEY_ID": "testkey",
                "R2_SECRET_ACCESS_KEY": "<test-secret>",
            }
        )
        assert main(["plan"]) == 0
        output = json.loads(capsys.readouterr().out)
        assert output["buckets"]["cvs"] == "loker-cvs-staging"
        assert output["buckets"]["exports"] == "loker-exports-staging"
        assert output["buckets"]["backups"] == "loker-backups-staging"
        assert output["private"] is True
        assert output["cors_origins"] == ["https://app-staging.loker.example.test"]
        assert any(
            rule["id"] == "expire-cv-raw" and rule["expiration_days"] == 30
            for rule in output["lifecycle"]
        )
        assert "<test-secret>" not in json.dumps(output)
    finally:
        os.environ.clear()
        os.environ.update(old)


def test_xml_build_and_parse_round_trip():
    cfg = _cfg()
    rules = parse_lifecycle_rules(build_lifecycle_xml(cfg).encode())
    assert rules == lifecycle_rules(cfg)
    origins = parse_cors_origins(build_cors_xml(cfg).encode())
    assert origins == cfg.cors_origins
    assert policy_is_public(json.dumps({"Statement": [{"Effect": "Allow", "Principal": "*"}]}).encode())
    assert not policy_is_public(json.dumps({"Statement": [{"Effect": "Allow", "Principal": {"AWS": ["arn:aws:iam::1:root"]}}]}).encode())


def test_admin_apply_and_verify_with_private_buckets():
    cfg = _cfg()
    requests: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bucket = request.url.path.strip("/")
        requests.append((request.method, bucket, request.url.query.decode()))
        if request.method == "GET" and request.url.params.get("policy") is not None:
            return httpx.Response(404)
        if request.method == "GET" and request.url.params.get("lifecycle") is not None:
            if "loker-cvs" in bucket:
                return httpx.Response(200, content=build_lifecycle_xml(cfg))
            return httpx.Response(200, content=build_lifecycle_xml(cfg))
        if request.method == "GET" and request.url.params.get("cors") is not None:
            return httpx.Response(200, content=build_cors_xml(cfg))
        return httpx.Response(200)

    admin = R2Admin(
        cfg,
        transport=httpx.MockTransport(handler),
        now_fn=lambda: datetime(2026, 12, 20, tzinfo=UTC),
    )
    applied = admin.apply()
    assert applied["ok"] is True and applied["private"] is True
    assert ("PUT", "loker-cvs", "lifecycle") in requests
    assert ("PUT", "loker-cvs", "cors") in requests
    assert ("PUT", "loker-exports", "cors") in requests
    assert ("PUT", "loker-backups", "lifecycle") in requests
    assert ("PUT", "loker-backups", "cors") not in requests
    verified = admin.verify()
    assert verified["ok"] is True and verified["private"] is True
    admin.close()


def test_admin_verify_rejects_public_policy_and_lifecycle_drift():
    cfg = _cfg()

    def public_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("policy") is not None:
            return httpx.Response(
                200,
                content=json.dumps(
                    {"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": "*"}]}
                ),
            )
        if request.url.params.get("lifecycle") is not None:
            return httpx.Response(200, content=build_lifecycle_xml(cfg))
        return httpx.Response(200, content=build_cors_xml(cfg))

    admin = R2Admin(cfg, transport=httpx.MockTransport(public_handler))
    with pytest.raises(R2AdminError) as exc:
        admin.verify()
    assert "public_policy" in exc.value.code
    with pytest.raises(R2AdminError) as exc:
        admin.apply()
    assert exc.value.code == "public_bucket_policy"
    admin.close()

    wrong_cfg = _cfg(export_retention_days=3)

    def drift_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("policy") is not None:
            return httpx.Response(404)
        if request.url.params.get("lifecycle") is not None:
            # Return the wrong lifecycle for exports only.
            body = build_lifecycle_xml(wrong_cfg) if "exports" in request.url.path else build_lifecycle_xml(cfg)
            return httpx.Response(200, content=body)
        return httpx.Response(200, content=build_cors_xml(cfg))

    admin = R2Admin(cfg, transport=httpx.MockTransport(drift_handler))
    with pytest.raises(R2AdminError) as exc:
        admin.verify()
    assert "lifecycle_mismatch" in exc.value.code
    admin.close()


def test_apply_requires_live_mode(monkeypatch, capsys):
    monkeypatch.setenv("R2_STORAGE_MODE", "test")
    monkeypatch.setenv("R2_CORS_ORIGINS", "https://app.loker.example.test")
    assert main(["apply"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["ok"] is False and output["error"] == "r2_storage_mode_must_be_live"
