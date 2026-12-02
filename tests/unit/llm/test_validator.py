import json

import pytest

from app.analysis.python_analyzer import PythonAnalyzer
from app.llm.schemas import ExplanationOutput
from app.llm.validator import (
    allowed_identifiers,
    mentioned_identifiers,
    sanitize_explanation,
    validate_explanation,
)

CODE = "def total(values):\n    result = sum(values)\n    return result\n\nprint(total([1, 2]))\n"
ANALYSIS = PythonAnalyzer().analyze(CODE)


def _sentence(text: str, segment_ids: list[str], identifiers: list[str] | None = None) -> dict:
    return {"text": text, "segment_ids": segment_ids, "identifiers": identifiers or []}


def _content(sentences: list[dict], confidence: str = "high", assumptions=None) -> str:
    return json.dumps(
        {"sentences": sentences, "confidence": confidence, "assumptions": assumptions or []}
    )


VALID = _content(
    [
        _sentence("`total` adds up the numbers in `values`.", ["seg_1"], ["total", "values"]),
        _sentence("It returns `result` and the script prints it.", ["seg_3", "seg_4"], ["result"]),
    ]
)


def test_validator_accepts_grounded_output() -> None:
    report = validate_explanation(VALID, ANALYSIS)

    assert report.ok
    assert report.output is not None
    assert len(report.output.sentences) == 2


@pytest.mark.parametrize("content", ["not json", "{}", '{"sentences": "x"}', ""])
def test_validator_rejects_schema_violations(content: str) -> None:
    report = validate_explanation(content, ANALYSIS)

    assert report.output is None
    assert not report.ok
    assert "schema" in report.errors[0]


def test_validator_rejects_extra_fields() -> None:
    payload = json.loads(VALID)
    payload["line_numbers"] = [1, 2]

    assert validate_explanation(json.dumps(payload), ANALYSIS).output is None


@pytest.mark.parametrize("count", [1, 5])
def test_validator_rejects_wrong_sentence_count(count: int) -> None:
    content = _content([_sentence("`total` sums values.", ["seg_1"])] * count)

    report = validate_explanation(content, ANALYSIS)

    assert any("2-4 sentences" in error for error in report.errors)


def test_validator_rejects_unknown_segment_id() -> None:
    content = _content(
        [_sentence("`total` sums.", ["seg_1"]), _sentence("Then it ends.", ["seg_99"])]
    )

    report = validate_explanation(content, ANALYSIS)

    assert report.errors == ("Sentence 2 uses unknown segment_id 'seg_99'.",)


def test_validator_rejects_sentence_without_segment_ids() -> None:
    content = _content([_sentence("`total` sums.", ["seg_1"]), _sentence("It ends.", [])])

    assert "Sentence 2 has no segment_ids." in validate_explanation(content, ANALYSIS).errors


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        (_sentence("It calls `numpy`.", ["seg_1"]), "'numpy'"),
        (_sentence("It sums.", ["seg_1"], ["average"]), "'average'"),
    ],
)
def test_validator_rejects_identifiers_not_in_code(sentence: dict, expected: str) -> None:
    content = _content([_sentence("`total` sums.", ["seg_1"]), sentence])

    report = validate_explanation(content, ANALYSIS)

    assert any(expected in error for error in report.errors)


@pytest.mark.parametrize("text", ["See line 3 for the loop.", "Lines 2 to 3 sum.", "On ln 4."])
def test_validator_rejects_line_number_references(text: str) -> None:
    content = _content([_sentence("`total` sums.", ["seg_1"]), _sentence(text, ["seg_2"])])

    report = validate_explanation(content, ANALYSIS)

    assert any("line number" in error for error in report.errors)


def test_validator_rejects_empty_and_overlong_sentences() -> None:
    content = _content([_sentence("   ", ["seg_1"]), _sentence("x" * 401, ["seg_2"])])

    errors = validate_explanation(content, ANALYSIS).errors

    assert "Sentence 1 is empty." in errors
    assert "Sentence 2 is longer than 400 characters." in errors


def test_validator_rejects_too_many_assumptions() -> None:
    payload = json.loads(VALID)
    payload["assumptions"] = ["a"] * 6

    errors = validate_explanation(json.dumps(payload), ANALYSIS).errors

    assert "List at most 5 assumptions." in errors


def test_allowed_identifiers_include_code_names_calls_and_builtins() -> None:
    allowed = allowed_identifiers(ANALYSIS)

    assert {"total", "values", "result", "sum", "print", "len", "return"} <= allowed
    assert "numpy" not in allowed


def test_mentioned_identifiers_skips_string_literals_and_splits_expressions() -> None:
    text = 'It opens `"log.txt"`, calls `total(values)` and checks `x.y >= 2`.'

    assert mentioned_identifiers(text) == ["total", "values", "x", "y"]


def test_sanitize_drops_invalid_anchors_and_forces_low_confidence() -> None:
    output = ExplanationOutput.model_validate(
        {
            "sentences": [
                _sentence(" `total` sums. ", ["seg_1", "seg_99"], ["total", "numpy"]),
                _sentence("   ", ["seg_2"]),
                *[_sentence("More.", ["seg_2"])] * 5,
            ],
            "confidence": "high",
            "assumptions": ["  ", "x" * 400, *["a"] * 6],
        }
    )

    cleaned = sanitize_explanation(output, ANALYSIS)

    assert cleaned.confidence == "low"
    assert len(cleaned.sentences) == 4
    assert cleaned.sentences[0].segment_ids == ["seg_1"]
    assert cleaned.sentences[0].identifiers == ["total"]
    assert cleaned.sentences[0].text == "`total` sums."
    assert len(cleaned.assumptions) == 5
    assert len(cleaned.assumptions[0]) == 300
