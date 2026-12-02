"""The eval CLI, end to end with FakeProvider. Never calls Groq."""

import json
import shutil
from pathlib import Path

import pytest

from app.core.config import Settings
from app.llm.adapters.fake import FakeProvider, FakeResponse
from evals import run_eval
from evals.cases import CASES_DIR, load_cases
from evals.report import EvalReport
from tests.conftest import FakeClock, make_settings

MODEL = "openai/gpt-oss-20b"
REPORT_NAME = "openai-gpt-oss-20b__explain.v1__2026-01-15.json"
SYNTAX_CASES = 4

FACTORIAL = {
    "id": "factorial",
    "language": "python",
    "description": "Recursive factorial.",
    "tags": ["recursion"],
    "code": "".join(
        [
            "def factorial(n):\n",
            "    if n <= 1:\n",
            "        return 1\n",
            "    return n * factorial(n - 1)\n",
        ]
    ),
    "expected": {
        "segment_kinds": ["function", "conditional", "return", "return"],
        "expected_segments": [
            {"id": "seg_1", "kind": "function", "name": "factorial"},
            {"id": "seg_2", "kind": "conditional", "name": None},
        ],
        "must_mention": [
            {"fact": "Recursion", "any_of": ["calls itself"]},
            {"fact": "Base case", "any_of": ["base case"]},
        ],
        "must_not_mention": [{"trap": "Claims a loop", "any_of": ["while loop"]}],
    },
}
BROKEN = {
    "id": "broken",
    "language": "python",
    "description": "Broken syntax.",
    "tags": ["broken syntax"],
    "code": "def f(:\n    return 1\n",
    "expected": {
        "syntax_error": True,
        "segment_kinds": [],
        "expected_segments": [],
        "must_mention": [],
        "must_not_mention": [],
    },
}


def _answer(*sentences: tuple[str, list[str]]) -> FakeResponse:
    return FakeResponse(
        content={
            "sentences": [
                {"text": text, "segment_ids": segment_ids, "identifiers": []}
                for text, segment_ids in sentences
            ],
            "confidence": "high",
            "assumptions": [],
        }
    )


# Valid for every parsable shared case: seg_1 always exists and no identifier is named.
GENERIC = _answer(("This code is explained here.", ["seg_1"]), ("It does its job.", ["seg_1"]))
INVALID = _answer(("Only one sentence.", ["seg_99"]))


class SleepRecorder:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


@pytest.fixture
def eval_settings() -> Settings:
    return make_settings()


@pytest.fixture
def models_yaml(tmp_path: Path, eval_settings: Settings) -> Path:
    path = tmp_path / "models.yaml"
    shutil.copyfile(eval_settings.models_config_path, path)
    return path


def _write_cases(directory: Path, *cases: dict[str, object]) -> Path:
    directory.mkdir()
    for case in cases:
        (directory / f"{case['id']}.json").write_text(json.dumps(case), encoding="utf-8")
    return directory


async def _run(
    argv: list[str],
    settings: Settings,
    provider: FakeProvider | None = None,
    sleep: SleepRecorder | None = None,
) -> int:
    args = run_eval.build_parser(settings).parse_args(argv)
    return await run_eval.run(
        args, settings, provider=provider, sleep=sleep or SleepRecorder(), clock=FakeClock()
    )


def _live_args(tmp_path: Path, models_yaml: Path, *extra: str) -> list[str]:
    return [
        "--live",
        "--model",
        MODEL,
        "--reports-dir",
        str(tmp_path / "reports"),
        "--models-config",
        str(models_yaml),
        *extra,
    ]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _report(tmp_path: Path) -> EvalReport:
    path = tmp_path / "reports" / REPORT_NAME
    return EvalReport.model_validate_json(path.read_text(encoding="utf-8"))


def _grounding_line(path: Path, model_id: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  - id: {model_id}")
    return next(line for line in lines[start:] if "eval_grounding:" in line)


async def test_without_a_mode_only_the_fact_check_runs(eval_settings: Settings) -> None:
    provider = FakeProvider(responses={})

    assert await _run([], eval_settings, provider) == run_eval.EXIT_OK
    assert provider.calls == []


async def test_fact_regression_stops_before_any_llm_call(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    wrong = json.loads(json.dumps(FACTORIAL))
    wrong["expected"]["segment_kinds"] = ["class"]
    cases = _write_cases(tmp_path / "cases", wrong)
    provider = FakeProvider(responses={"*": [GENERIC]})

    exit_code = await _run(
        [*_live_args(tmp_path, models_yaml), "--cases", str(cases)], eval_settings, provider
    )

    assert exit_code == run_eval.EXIT_FACTS_FAILED
    assert provider.calls == []


async def test_live_run_scores_every_shared_case_and_writes_the_report(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    llm_cases = len(load_cases()) - SYNTAX_CASES
    provider = FakeProvider(responses={"*": [GENERIC] * llm_cases})

    exit_code = await _run(_live_args(tmp_path, models_yaml), eval_settings, provider)

    report = _report(tmp_path)
    assert exit_code == run_eval.EXIT_OK
    assert len(provider.calls) == llm_cases
    assert {call.model for call in provider.calls} == {MODEL}
    assert report.completed is True
    assert (report.model, report.prompt_version, report.source) == (MODEL, "explain.v1", "live")
    assert report.totals.cases == len(load_cases())
    assert report.totals.llm_cases == llm_cases
    assert report.totals.syntax_rejected == SYNTAX_CASES
    assert report.totals.grounding_rate == 1.0
    assert {result.outcome for result in report.cases} == {"ok", "syntax_rejected"}


async def test_report_scores_grounding_recall_violations_and_segments(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    cases = _write_cases(tmp_path / "cases", FACTORIAL, BROKEN)
    answer = _answer(
        ("`factorial` calls itself on a smaller number.", ["seg_1"]),
        ("It is not a while loop.", ["seg_4"]),
    )
    provider = FakeProvider(responses={"*": [INVALID, answer]})

    exit_code = await _run(
        [*_live_args(tmp_path, models_yaml), "--cases", str(cases)], eval_settings, provider
    )

    report = _report(tmp_path)
    broken, factorial = report.cases
    assert exit_code == run_eval.EXIT_OK
    assert broken.outcome == "syntax_rejected"
    assert broken.grounded is None
    assert broken.llm_calls == 0
    assert factorial.outcome == "repaired"
    assert factorial.grounded is False
    assert factorial.first_try_errors != []
    assert factorial.llm_calls == 2
    assert factorial.must_mention_found == ["Recursion"]
    assert factorial.must_mention_missed == ["Base case"]
    assert factorial.must_mention_recall == 0.5
    assert factorial.must_not_mention_violations == ["Claims a loop"]
    assert factorial.segments_cited == ["seg_1"]
    assert factorial.segment_accuracy == 0.5
    assert report.totals.model_dump() == {
        "cases": 2,
        "llm_cases": 1,
        "syntax_rejected": 1,
        "errors": 0,
        "grounded": 0,
        "grounding_rate": 0.0,
        "must_mention_recall": 0.5,
        "must_not_mention_violations": 1,
        "cases_with_violations": 1,
        "segment_accuracy": 0.5,
        "input_tokens": 240,
        "output_tokens": 120,
    }


async def test_live_run_waits_out_a_rate_limit_and_stays_on_the_model(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    cases = _write_cases(tmp_path / "cases", FACTORIAL)
    limited = FakeResponse(error="rate_limited", retry_after_s=7.0)
    provider = FakeProvider(responses={"*": [limited, GENERIC]})
    sleep = SleepRecorder()

    exit_code = await _run(
        [*_live_args(tmp_path, models_yaml), "--cases", str(cases)], eval_settings, provider, sleep
    )

    assert exit_code == run_eval.EXIT_OK
    assert sleep.waits == [7.0]
    assert _report(tmp_path).cases[0].outcome == "ok"


async def test_write_score_sets_eval_grounding_for_that_model_only(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    before = _read(models_yaml).splitlines()
    llm_cases = len(load_cases()) - SYNTAX_CASES
    provider = FakeProvider(responses={"*": [GENERIC] * llm_cases})

    exit_code = await _run(
        _live_args(tmp_path, models_yaml, "--write-score"), eval_settings, provider
    )

    after = _read(models_yaml).splitlines()
    changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    assert exit_code == run_eval.EXIT_OK
    assert _grounding_line(models_yaml, MODEL) == "    eval_grounding: 1.000"
    assert len(changed) == 1


async def test_write_score_is_refused_when_a_case_errors(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    before = _read(models_yaml)
    llm_cases = len(load_cases()) - SYNTAX_CASES
    responses = [FakeResponse(error="bad_request"), *[GENERIC] * (llm_cases - 1)]
    provider = FakeProvider(responses={"*": responses})

    exit_code = await _run(
        _live_args(tmp_path, models_yaml, "--write-score"), eval_settings, provider
    )

    report = _report(tmp_path)
    assert exit_code == run_eval.EXIT_RUN_INCOMPLETE
    assert _read(models_yaml) == before
    assert report.completed is False
    assert report.totals.errors == 1
    assert [r.error for r in report.cases if r.outcome == "error"] == [
        "upstream-llm-error: Recorded bad request."
    ]


async def test_an_unavailable_model_stops_the_run_without_writing_a_score(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    before = _read(models_yaml)
    provider = FakeProvider(responses={"*": [FakeResponse(error="unavailable")]})

    exit_code = await _run(
        _live_args(tmp_path, models_yaml, "--write-score"), eval_settings, provider
    )

    report = _report(tmp_path)
    assert exit_code == run_eval.EXIT_RUN_INCOMPLETE
    assert _read(models_yaml) == before
    assert report.aborted_reason is not None
    assert len(provider.calls) == 1


@pytest.mark.parametrize(
    "extra",
    [
        ["--write-score"],
        ["--live", "--write-score", "--cases", str(CASES_DIR.parent)],
        ["--live", "--model", "unknown/model"],
    ],
)
async def test_usage_errors_make_no_llm_call(
    extra: list[str], eval_settings: Settings, models_yaml: Path
) -> None:
    provider = FakeProvider(responses={"*": [GENERIC]})

    exit_code = await _run([*extra, "--models-config", str(models_yaml)], eval_settings, provider)

    assert exit_code == run_eval.EXIT_USAGE
    assert provider.calls == []


async def test_live_run_needs_an_api_key(
    tmp_path: Path, eval_settings: Settings, models_yaml: Path
) -> None:
    exit_code = await _run(_live_args(tmp_path, models_yaml), eval_settings)

    assert exit_code == run_eval.EXIT_USAGE
    assert not (tmp_path / "reports").exists()
