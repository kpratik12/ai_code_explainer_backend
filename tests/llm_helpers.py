"""Test helpers for the LLM layer. Test model IDs are synthetic (`test/model-a`, …)."""

from app.core.clock import Clock
from app.llm.models import BreakerPolicy, ModelRegistry, ModelsConfig

MODEL_A = "test/model-a"
MODEL_B = "test/model-b"
MODEL_C = "test/model-c"
BREAKER = BreakerPolicy(failure_threshold=5, open_s=30.0)


def models_config(**overrides: object) -> ModelsConfig:
    """A valid registry config with two enabled models and one disabled preview."""
    raw: dict[str, object] = {
        "default": MODEL_A,
        "fallback_order": [MODEL_A, MODEL_B],
        "models": [
            {
                "id": MODEL_A,
                "label": "Model A",
                "description": "Best.",
                "status": "production",
                "enabled": True,
                "strict_json_schema": True,
                "max_output_tokens": 2000,
                "eval_grounding": 0.95,
            },
            {
                "id": MODEL_B,
                "label": "Model B",
                "status": "production",
                "enabled": True,
                "strict_json_schema": True,
                "max_output_tokens": 1000,
                "eval_grounding": 0.92,
            },
            {
                "id": MODEL_C,
                "label": "Model C",
                "status": "preview",
                "enabled": False,
                "strict_json_schema": True,
                "max_output_tokens": 2000,
            },
        ],
    }
    raw.update(overrides)
    return ModelsConfig.model_validate(raw)


def make_registry(clock: Clock, **overrides: object) -> ModelRegistry:
    """A registry over `models_config()`."""
    return ModelRegistry(models_config(**overrides), clock, BREAKER)
