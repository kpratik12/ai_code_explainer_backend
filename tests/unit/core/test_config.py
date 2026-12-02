import pydantic
import pytest

from tests.conftest import make_settings


def test_settings_split_comma_separated_cors_origins() -> None:
    settings = make_settings(cors_allowed_origins="http://a.test, http://b.test,")

    assert settings.cors_allowed_origins == ["http://a.test", "http://b.test"]


def test_settings_reject_temperature_above_limit() -> None:
    with pytest.raises(pydantic.ValidationError):
        make_settings(llm_temperature=0.3)


def test_settings_reject_more_than_two_same_model_retries() -> None:
    with pytest.raises(pydantic.ValidationError):
        make_settings(llm_max_retries=3)


def test_settings_require_groq_key_in_production() -> None:
    with pytest.raises(pydantic.ValidationError, match="GROQ_API_KEY"):
        make_settings(app_env="production")


def test_settings_accept_production_with_key() -> None:
    settings = make_settings(app_env="production", groq_api_key="placeholder-key")

    assert settings.is_production
