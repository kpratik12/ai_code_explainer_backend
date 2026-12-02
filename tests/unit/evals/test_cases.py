import json
from collections import Counter
from pathlib import Path

import pytest

from app.core.security import InputLimits
from evals.cases import (
    CASES_DIR,
    SCHEMA_PATH,
    EvalCaseError,
    ExpectedFacts,
    load_cases,
    render_case_schema,
)
from evals.run_eval import check_facts

LIMITS = InputLimits(max_bytes=20_480, max_lines=400)
CASES_PER_LANGUAGE = 15
SYNTAX_CASES_PER_LANGUAGE = 2


def test_shared_cases_cover_both_languages_equally() -> None:
    cases = load_cases()

    assert Counter(case.language for case in cases) == {
        "python": CASES_PER_LANGUAGE,
        "javascript": CASES_PER_LANGUAGE,
    }


def test_shared_cases_have_two_syntax_error_cases_per_language() -> None:
    broken = Counter(case.language for case in load_cases() if case.expected.syntax_error)

    assert broken == {"python": SYNTAX_CASES_PER_LANGUAGE, "javascript": SYNTAX_CASES_PER_LANGUAGE}


def test_shared_cases_include_prompt_injection_in_both_languages() -> None:
    injected = {case.language for case in load_cases() if "prompt injection" in case.tags}

    assert injected == {"python", "javascript"}


async def test_shared_cases_match_the_real_analyzer() -> None:
    assert await check_facts(load_cases(), LIMITS) == {}


def test_case_schema_file_is_up_to_date() -> None:
    assert SCHEMA_PATH.read_text(encoding="utf-8") == render_case_schema(), (
        "Regenerate with: uv run python -m evals.cases"
    )


def test_load_cases_rejects_an_id_that_does_not_match_the_file_name(tmp_path: Path) -> None:
    first = sorted(CASES_DIR.glob("*.json"))[0]
    case = json.loads(first.read_text(encoding="utf-8"))
    (tmp_path / "renamed.json").write_text(json.dumps(case), encoding="utf-8")

    with pytest.raises(EvalCaseError, match="must match the file name"):
        load_cases(tmp_path)


def test_syntax_error_cases_must_not_list_facts() -> None:
    with pytest.raises(ValueError, match="syntax_error cases"):
        ExpectedFacts.model_validate(
            {
                "syntax_error": True,
                "segment_kinds": [],
                "expected_segments": [],
                "must_mention": [{"fact": "x", "any_of": ["x"]}],
                "must_not_mention": [],
            }
        )


def test_parsable_cases_need_facts_and_traps() -> None:
    with pytest.raises(ValueError, match="cases need"):
        ExpectedFacts.model_validate(
            {
                "segment_kinds": ["function"],
                "expected_segments": [{"id": "seg_1", "kind": "function", "name": "f"}],
                "must_mention": [{"fact": "x", "any_of": ["x"]}],
                "must_not_mention": [],
            }
        )
