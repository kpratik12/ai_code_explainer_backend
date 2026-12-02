"""Contract: every structured-output schema obeys Groq strict-mode rules."""

from collections.abc import Iterator

from app.llm.schemas import EXPLANATION_SCHEMA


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
