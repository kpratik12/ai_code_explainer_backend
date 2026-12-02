"""Contract: every structured-output schema obeys Groq strict-mode rules."""

from collections.abc import Iterator

from app.llm.schemas import EXPLANATION_SCHEMA, OPTIMIZATION_SCHEMA


def _objects(node: object) -> Iterator[dict[str, object]]:
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for item in node:
            yield from _objects(item)


def test_every_object_forbids_additional_properties_and_requires_all() -> None:
    objects = list(_objects(dict(EXPLANATION_SCHEMA.json_schema)))

    assert len(objects) == 2
    for obj in objects:
        properties = obj["properties"]
        assert isinstance(properties, dict)
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(properties)


def test_schema_has_no_refs_and_is_named() -> None:
    text = str(EXPLANATION_SCHEMA.json_schema)

    assert "$ref" not in text
    assert "$defs" not in text
    assert EXPLANATION_SCHEMA.name == "code_explanation"


def test_schema_never_asks_for_line_numbers() -> None:
    text = str(EXPLANATION_SCHEMA.json_schema).lower()

    assert "line" not in text
    assert "range" not in text


def test_optimization_schema_is_strict_flat_and_named() -> None:
    schema = dict(OPTIMIZATION_SCHEMA.json_schema)
    objects = list(_objects(schema))

    assert len(objects) == 1
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["optimized_code", "changes", "confidence", "assumptions"]
    assert "$ref" not in str(schema)
    assert OPTIMIZATION_SCHEMA.name == "code_optimization"


def test_optimization_schema_never_asks_for_line_numbers() -> None:
    text = str(OPTIMIZATION_SCHEMA.json_schema).lower()

    assert "line" not in text
    assert "range" not in text
