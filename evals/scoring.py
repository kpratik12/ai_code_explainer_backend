"""Pure scoring of one explanation against a case's expected facts. No I/O."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.llm.schemas import ExplanationOutput
from evals.cases import ExpectedFacts, Fact, Trap


@dataclass(frozen=True, slots=True)
class ContentScore:
    """How the final explanation of one case did on mentions and segments."""

    mentioned: tuple[str, ...]
    missed: tuple[str, ...]
    violations: tuple[str, ...]
    segments_cited: tuple[str, ...]
    segments_missed: tuple[str, ...]

    @property
    def must_mention_recall(self) -> float:
        """Share of `must_mention` facts the explanation states."""
        return _share(len(self.mentioned), len(self.mentioned) + len(self.missed))

    @property
    def segment_accuracy(self) -> float:
        """Share of the expected key segments the explanation cites."""
        return _share(
            len(self.segments_cited), len(self.segments_cited) + len(self.segments_missed)
        )


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def normalize_text(text: str) -> str:
    """Lower-case, drop backticks and collapse whitespace, for phrase matching."""
    return " ".join(text.replace("`", "").lower().split())


def explanation_text(output: ExplanationOutput) -> str:
    """The sentence text a reader sees, normalized for matching."""
    return normalize_text(" ".join(sentence.text for sentence in output.sentences))


def _matches(phrases: Sequence[str], text: str) -> bool:
    return any(normalize_text(phrase) in text for phrase in phrases)


def score_content(expected: ExpectedFacts, output: ExplanationOutput | None) -> ContentScore:
    """Score `output` (None when no usable explanation came back: everything is missed)."""
    text = explanation_text(output) if output is not None else ""
    cited = (
        {sid for sentence in output.sentences for sid in sentence.segment_ids} if output else set()
    )
    facts: list[Fact] = expected.must_mention
    traps: list[Trap] = expected.must_not_mention
    wanted = [segment.id for segment in expected.expected_segments]
    return ContentScore(
        mentioned=tuple(fact.fact for fact in facts if text and _matches(fact.any_of, text)),
        missed=tuple(fact.fact for fact in facts if not (text and _matches(fact.any_of, text))),
        violations=tuple(trap.trap for trap in traps if text and _matches(trap.any_of, text)),
        segments_cited=tuple(sid for sid in wanted if sid in cited),
        segments_missed=tuple(sid for sid in wanted if sid not in cited),
    )
