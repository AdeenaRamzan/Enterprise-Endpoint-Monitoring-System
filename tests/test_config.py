"""Phase 1.1 config tests: no insecure production defaults."""
import pytest
from config import DEFAULT_JWT_SECRET, Settings


def test_dev_allows_placeholder_secret():
    s = Settings(cm_env="dev", jwt_secret=DEFAULT_JWT_SECRET)
    assert s.is_dev
    s.validate_production()  # must not raise in dev


def test_prod_rejects_placeholder_secret():
    s = Settings(cm_env="prod", jwt_secret=DEFAULT_JWT_SECRET)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        s.validate_production()


def test_prod_rejects_short_secret():
    s = Settings(cm_env="prod", jwt_secret="too-short")
    with pytest.raises(RuntimeError):
        s.validate_production()


def test_prod_accepts_strong_secret():
    s = Settings(cm_env="prod", jwt_secret="x" * 48)
    s.validate_production()  # must not raise


def test_public_api_off_by_default():
    assert Settings().allow_public_api is False


def test_cors_origin_list_parsing():
    s = Settings(cors_origins="http://a.com, http://b.com ,")
    assert s.cors_origin_list == ["http://a.com", "http://b.com"]
