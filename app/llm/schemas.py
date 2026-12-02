"""Structured-output models and their strict JSON schemas (Groq `strict: true` rules).

Strict rules: every object has `additionalProperties: false`, every property is `required`,
optional fields are `anyOf: [<type>, {"type": "null"}]`, and `$ref`s are inlined.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.llm.provider import JsonSchemaSpec

Confidence = Literal["high", "medium", "low"]

# Keywords Groq strict mode does not need; length/count limits are enforced by the validator.
_DROPPED_KEYWORDS = frozenset(
    {"title", "default", "minItems", "maxItems", "minLength", "maxLength", "examples"}
)


class SentenceOutput(BaseModel):
    """One explanation sentence, anchored to AST segments by ID."""

    model_config = ConfigDict(extra="forbid")

    text: str
    segment_ids: list[str]
    identifiers: list[str]


class ExplanationOutput(BaseModel):
    """What the model must return for an explanation."""

    model_config = ConfigDict(extra="forbid")

    sentences: list[SentenceOutput]
    confidence: Confidence
    assumptions: list[str]


class OptimizationOutput(BaseModel):
    """What the model must return for an optimized version of the code."""

    model_config = ConfigDict(extra="forbid")

    optimized_code: str
    changes: list[str]
    confidence: Confidence
    assumptions: list[str]


def strict_json_schema(model: type[BaseModel]) -> dict[str, object]:
    """Pydantic JSON schema rewritten to satisfy strict structured-output rules."""
    raw = model.model_json_schema()
    definitions = raw.pop("$defs", {})
    strict = _strictify(raw, definitions if isinstance(definitions, dict) else {})
    if not isinstance(strict, dict):
        raise TypeError("A model schema must be an object")
    return strict


def _strictify(node: object, definitions: dict[str, object]) -> object:
    if isinstance(node, list):
        return [_strictify(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if isinstance(reference, str):
        return _strictify(definitions[reference.rsplit("/", 1)[-1]], definitions)
    result = {
        key: _strictify(value, definitions)
        for key, value in node.items()
        if key not in _DROPPED_KEYWORDS
    }
    if result.get("type") == "object":
        properties = result.get("properties", {})
        result["additionalProperties"] = False
        result["required"] = list(properties) if isinstance(properties, dict) else []
    return result


EXPLANATION_SCHEMA = JsonSchemaSpec(
    name="code_explanation", json_schema=strict_json_schema(ExplanationOutput)
)
OPTIMIZATION_SCHEMA = JsonSchemaSpec(
    name="code_optimization", json_schema=strict_json_schema(OptimizationOutput)
)
