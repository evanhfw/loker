import json

import pytest

from loker_ai.cv_parser import extract_text
from loker_ai.cv_smoke import _require_staging, build_sample_pdf, main


def test_smoke_sample_pdf_is_parseable_and_synthetic():
    pdf = build_sample_pdf()
    assert pdf.startswith(b"%PDF-1.4")
    assert len(pdf) < 2 * 1024 * 1024
    text = extract_text(pdf, "application/pdf")
    assert "Backend Engineer | Example Corp | Jakarta" in text
    assert "Python, Go, PostgreSQL" in text
    assert "smoke@example.invalid" in text


def test_smoke_refuses_non_staging_and_missing_confirmation(monkeypatch, capsys):
    with pytest.raises(RuntimeError):
        _require_staging({"APP_ENV": "production"})
    with pytest.raises(RuntimeError):
        _require_staging({"APP_ENV": "development"})
    _require_staging({"APP_ENV": "staging"})

    monkeypatch.setenv("APP_ENV", "production")
    assert main(["--confirm-staging"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output == {"ok": False, "error_type": "RuntimeError"}

    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.delenv("SMOKE_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(["--confirm-staging"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output == {"ok": False, "error_type": "RuntimeError"}
