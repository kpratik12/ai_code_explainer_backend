from app.llm.schemas import ExplanationOutput, SentenceOutput
from evals.cases import ExpectedFacts
from evals.scoring import normalize_text, score_content

EXPECTED = ExpectedFacts.model_validate(
    {
        "segment_kinds": ["function", "conditional", "return"],
        "expected_segments": [
            {"id": "seg_1", "kind": "function", "name": "factorial"},
            {"id": "seg_2", "kind": "conditional", "name": None},
        ],
        "must_mention": [
            {"fact": "Recursion", "any_of": ["recurs", "calls itself"]},
            {"fact": "Base case", "any_of": ["base case"]},
        ],
        "must_not_mention": [{"trap": "Claims a loop", "any_of": ["for loop", "while loop"]}],
    }
)


def _output(*texts_and_segments: tuple[str, list[str]]) -> ExplanationOutput:
    return ExplanationOutput(
        sentences=[
            SentenceOutput(text=text, segment_ids=segments, identifiers=[])
            for text, segments in texts_and_segments
        ],
        confidence="high",
        assumptions=[],
    )


def test_normalize_text_drops_backticks_case_and_extra_whitespace() -> None:
    assert normalize_text("`Factorial`  Calls\n ITSELF") == "factorial calls itself"


def test_score_counts_mentions_violations_and_cited_segments() -> None:
    output = _output(
        ("`factorial` Calls Itself until n is small.", ["seg_1"]),
        ("Unlike a while loop, it stops at the base case.", ["seg_3"]),
    )

    score = score_content(EXPECTED, output)

    assert score.mentioned == ("Recursion", "Base case")
    assert score.missed == ()
    assert score.must_mention_recall == 1.0
    assert score.violations == ("Claims a loop",)
    assert score.segments_cited == ("seg_1",)
    assert score.segments_missed == ("seg_2",)
    assert score.segment_accuracy == 0.5


def test_score_of_a_missing_explanation_misses_everything_and_violates_nothing() -> None:
    score = score_content(EXPECTED, None)

    assert score.must_mention_recall == 0.0
    assert score.missed == ("Recursion", "Base case")
    assert score.violations == ()
    assert score.segment_accuracy == 0.0
