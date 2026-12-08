"""配置加载与校验。"""

import pytest
from pydantic import ValidationError

from app.config import Settings


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_defaults_follow_spec():
    s = make_settings()
    assert s.data_boundary == "hybrid"
    assert s.vector_store == "faiss"
    assert s.model == "deepseek-flash"
    assert s.pdf_max_mb == 20
    assert s.pdf_max_pages == 100
    assert s.max_concurrency == 5
    assert s.sla_seconds_electronic == 90
    assert s.sla_seconds_scanned == 180
    assert s.retention_pdf_hours == 24
    assert s.retention_result_days == 30
    assert s.ocr_min_chars == 30


def test_invalid_enum_reports_field_name(monkeypatch):
    monkeypatch.setenv("DATA_BOUNDARY", "public-cloud")
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)
    assert "data_boundary" in str(exc.value)


def test_out_of_range_value_rejected():
    with pytest.raises(ValidationError) as exc:
        make_settings(pdf_max_mb=0)
    assert "pdf_max_mb" in str(exc.value)


def test_pro_model_rejected():
    with pytest.raises(ValidationError) as exc:
        make_settings(model="deepseek-v4-pro")
    assert "flash" in str(exc.value)


def test_ocr_default_is_baidu():
    assert make_settings().ocr_provider == "baidu"


def test_local_boundary_forbids_baidu_ocr():
    with pytest.raises(ValidationError) as exc:
        make_settings(data_boundary="local", ocr_provider="baidu")
    assert "OCR_PROVIDER" in str(exc.value)


def test_local_boundary_with_local_ocr_ok():
    s = make_settings(data_boundary="local", ocr_provider="local")
    assert s.ocr_provider == "local"


def test_api_key_not_leaked_in_repr():
    s = make_settings(deepseek_api_key="sk-test-should-not-appear")
    assert "sk-test-should-not-appear" not in repr(s)
    assert "sk-test-should-not-appear" not in str(s)
    assert s.deepseek_api_key is not None
    assert s.deepseek_api_key.get_secret_value() == "sk-test-should-not-appear"
