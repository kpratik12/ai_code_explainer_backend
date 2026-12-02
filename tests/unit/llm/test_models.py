import shutil
from pathlib import Path

import pydantic
import pytest

from app.core.config import BACKEND_ROOT
from app.core.errors import ValidationError
from app.llm.models import (
    ModelRegistry,
    ModelRegistryError,
    load_models_config,
    write_eval_grounding,
)
from app.llm.provider import RateLimitSnapshot
from tests.conftest import FakeClock
from tests.llm_helpers import BREAKER, MODEL_A, MODEL_B, MODEL_C, make_registry, models_config

REAL_CONFIG = BACKEND_ROOT / "config" / "models.yaml"
SECOND_MODEL = "openai/gpt-oss-20b"


def test_real_models_yaml_loads_with_enabled_default(clock: FakeClock) -> None:
    registry = ModelRegistry.from_file(REAL_CONFIG, clock, BREAKER)

    enabled = [entry.id for entry in registry.enabled_entries()]
    assert registry.default_id in enabled
    assert len(enabled) == 3
    assert all(entry.strict_json_schema for entry in registry.enabled_entries())


def test_real_models_yaml_is_refused_in_production_until_evals_recorded(
    clock: FakeClock,
) -> None:
    with pytest.raises(ModelRegistryError, match="eval_grounding"):
        ModelRegistry.from_file(REAL_CONFIG, clock, BREAKER, require_eval=True)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"default": MODEL_C}, "missing or disabled"),
        ({"default": "test/unknown"}, "missing or disabled"),
        ({"fallback_order": [MODEL_A, MODEL_C]}, "fallback_order"),
    ],
)
def test_models_config_rejects_inconsistent_files(
    overrides: dict[str, object], message: str
) -> None:
    with pytest.raises(pydantic.ValidationError, match=message):
        models_config(**overrides)


def test_models_config_rejects_enabled_model_without_strict_schema() -> None:
    models = models_config().model_dump()["models"]
    models[1]["strict_json_schema"] = False

    with pytest.raises(pydantic.ValidationError, match="strict_json_schema"):
        models_config(models=models)


def test_models_config_rejects_duplicate_ids() -> None:
    models = models_config().model_dump()["models"]
    models[1]["id"] = MODEL_A

    with pytest.raises(pydantic.ValidationError, match="unique"):
        models_config(models=models)


def test_from_file_wraps_invalid_yaml(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "models.yaml"
    path.write_text("default: [unclosed", encoding="utf-8")

    with pytest.raises(ModelRegistryError):
        ModelRegistry.from_file(path, clock, BREAKER)


def test_default_override_must_be_enabled(clock: FakeClock) -> None:
    with pytest.raises(ModelRegistryError, match="LLM_DEFAULT_MODEL"):
        ModelRegistry(models_config(), clock, BREAKER, default_override=MODEL_C)


def test_default_override_replaces_default(clock: FakeClock) -> None:
    registry = ModelRegistry(models_config(), clock, BREAKER, default_override=MODEL_B)

    assert registry.resolve(None).id == MODEL_B


def test_resolve_returns_spec_for_enabled_model(clock: FakeClock) -> None:
    spec = make_registry(clock).resolve(MODEL_B)

    assert (spec.id, spec.max_output_tokens) == (MODEL_B, 1000)


@pytest.mark.parametrize("model_id", [MODEL_C, "test/unknown", "openai/not-allowlisted"])
def test_resolve_rejects_disabled_or_unknown_models(clock: FakeClock, model_id: str) -> None:
    with pytest.raises(ValidationError):
        make_registry(clock).resolve(model_id)


def test_rate_limited_model_is_unavailable_until_retry_after(clock: FakeClock) -> None:
    registry = make_registry(clock)

    registry.mark_rate_limited(MODEL_A, 12)
    blocked = registry.availability(MODEL_A)
    clock.advance(12.5)

    assert (blocked.available, blocked.reason) == (False, "rate_limited")
    assert blocked.available_after is not None
    assert registry.is_available(MODEL_A)


def test_exhausted_token_budget_blocks_until_reset(clock: FakeClock) -> None:
    registry = make_registry(clock)

    registry.update_rate_limits(MODEL_A, RateLimitSnapshot(remaining_tokens=0, reset_tokens_s=5))

    assert not registry.is_available(MODEL_A)
    clock.advance(6)
    assert registry.is_available(MODEL_A)


def test_exhausted_request_budget_blocks_until_reset(clock: FakeClock) -> None:
    registry = make_registry(clock)

    registry.update_rate_limits(
        MODEL_B, RateLimitSnapshot(remaining_requests=0, reset_requests_s=60)
    )

    assert not registry.is_available(MODEL_B)


def test_circuit_opens_after_five_consecutive_failures_for_thirty_seconds(
    clock: FakeClock,
) -> None:
    registry = make_registry(clock)

    for _ in range(4):
        registry.record_failure(MODEL_A)
    still_closed = registry.is_available(MODEL_A)
    registry.record_failure(MODEL_A)
    opened = registry.availability(MODEL_A)
    clock.advance(30.1)

    assert still_closed
    assert opened.reason == "circuit_open"
    assert registry.is_available(MODEL_A)


def test_success_resets_failure_count(clock: FakeClock) -> None:
    registry = make_registry(clock)

    for _ in range(4):
        registry.record_failure(MODEL_A)
    registry.record_success(MODEL_A)
    registry.record_failure(MODEL_A)

    assert registry.is_available(MODEL_A)


def test_disabled_model_is_hidden_and_rejected(clock: FakeClock) -> None:
    registry = make_registry(clock)

    registry.disable(MODEL_B)

    assert [entry.id for entry in registry.enabled_entries()] == [MODEL_A]
    assert registry.availability(MODEL_B).reason == "disabled"
    with pytest.raises(ValidationError):
        registry.resolve(MODEL_B)


def test_first_available_fallback_skips_excluded_and_unavailable(clock: FakeClock) -> None:
    registry = make_registry(clock)

    first = registry.first_available_fallback(exclude=MODEL_A)
    registry.mark_rate_limited(MODEL_B, 10)
    none_left = registry.first_available_fallback(exclude=MODEL_A)

    assert first is not None
    assert first.id == MODEL_B
    assert none_left is None


def test_unknown_models_are_ignored_by_state_updates(clock: FakeClock) -> None:
    registry = make_registry(clock)

    registry.record_failure("test/unknown")
    registry.record_success("test/unknown")
    registry.disable("test/unknown")
    registry.mark_rate_limited("test/unknown", 1)

    assert not registry.is_available("test/unknown")


@pytest.fixture
def models_yaml(tmp_path: Path) -> Path:
    path = tmp_path / "models.yaml"
    shutil.copyfile(REAL_CONFIG, path)
    return path


def _grounding(path: Path, model_id: str) -> float | None:
    entries = {entry.id: entry for entry in load_models_config(path).models}
    return entries[model_id].eval_grounding


def test_write_eval_grounding_updates_only_that_model_and_keeps_comments(
    models_yaml: Path,
) -> None:
    before = models_yaml.read_text(encoding="utf-8").splitlines()

    write_eval_grounding(models_yaml, SECOND_MODEL, 0.93333)

    after = models_yaml.read_text(encoding="utf-8").splitlines()
    changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    assert changed == [("    eval_grounding: null", "    eval_grounding: 0.933")]
    assert _grounding(models_yaml, SECOND_MODEL) == 0.933


def test_write_eval_grounding_keeps_a_trailing_comment(models_yaml: Path) -> None:
    default = load_models_config(models_yaml).default

    write_eval_grounding(models_yaml, default, 0.95)

    text = models_yaml.read_text(encoding="utf-8")
    assert "eval_grounding: 0.950 # set from the eval run" in text
    assert _grounding(models_yaml, default) == 0.95


def test_write_eval_grounding_rejects_an_unknown_model(models_yaml: Path) -> None:
    before = models_yaml.read_text(encoding="utf-8")

    with pytest.raises(ModelRegistryError, match="not in the model registry"):
        write_eval_grounding(models_yaml, "unknown/model", 0.95)
    assert models_yaml.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("score", [-0.1, 1.5])
def test_write_eval_grounding_rejects_scores_outside_zero_to_one(
    models_yaml: Path, score: float
) -> None:
    with pytest.raises(ModelRegistryError, match="within"):
        write_eval_grounding(models_yaml, SECOND_MODEL, score)


def test_write_eval_grounding_needs_an_existing_line(tmp_path: Path) -> None:
    path = tmp_path / "models.yaml"
    path.write_text(
        "default: a/b\nfallback_order: []\nmodels:\n  - id: a/b\n    label: A\n"
        "    status: production\n    enabled: true\n    strict_json_schema: true\n"
        "    max_output_tokens: 100\n",
        encoding="utf-8",
    )

    with pytest.raises(ModelRegistryError, match="no `eval_grounding:` line"):
        write_eval_grounding(path, "a/b", 0.95)


def test_load_models_config_wraps_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ModelRegistryError, match="Cannot read"):
        load_models_config(tmp_path / "missing.yaml")
