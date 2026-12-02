"""Builds LLM prompts from versioned prompt files, AST facts and (redacted) code."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.analysis.base import CodeAnalysis
from app.llm.provider import ChatMessage

PROMPTS_DIR = Path(__file__).parent / "prompts"
LINE_NUMBER_WIDTH = 4
MAX_REPAIR_ECHO_CHARS = 8_000
_PROMPT_VERSION = re.compile(r"^[a-z_]+\.v[0-9]+$")


class PromptNotFoundError(Exception):
    """The configured prompt version has no file."""


@dataclass(frozen=True, slots=True)
class Prompt:
    """A ready-to-send prompt."""

    version: str
    system: str
    messages: tuple[ChatMessage, ...]


@lru_cache(maxsize=16)
def load_prompt(version: str) -> str:
    """Read `prompts/<version>.md` (e.g. `explain.v1`)."""
    if not _PROMPT_VERSION.fullmatch(version):
        raise PromptNotFoundError(f"Invalid prompt version {version!r}")
    path = PROMPTS_DIR / f"{version}.md"
    if not path.is_file():
        raise PromptNotFoundError(f"No prompt file for {version!r}")
    return path.read_text(encoding="utf-8").strip()


def analysis_facts(analysis: CodeAnalysis) -> str:
    """The AST facts the model may rely on, as compact JSON."""
    facts = {
        "language": analysis.language,
        "segments": [
            {
                "id": segment.id,
                "kind": segment.kind,
                "name": segment.name,
                "start_line": segment.start_line,
                "end_line": segment.end_line,
                "parent_id": segment.parent_id,
            }
            for segment in analysis.segments
        ],
        "definitions": [
            {"name": symbol.name, "kind": symbol.kind} for symbol in analysis.symbols.definitions
        ],
        "calls": analysis.symbols.calls,
    }
    return json.dumps(facts, ensure_ascii=False, separators=(",", ":"))


def number_lines(code: str) -> str:
    """Prefix every line with its 1-based number: `   3 | x = 1`."""
    return "\n".join(
        f"{number:>{LINE_NUMBER_WIDTH}} | {line}"
        for number, line in enumerate(code.split("\n"), start=1)
    )


def _code_prompt(version: str, code: str, analysis: CodeAnalysis) -> Prompt:
    user = (
        f"<analysis>\n{analysis_facts(analysis)}\n</analysis>\n\n"
        f'<code language="{analysis.language}">\n{number_lines(code)}\n</code>'
    )
    return Prompt(
        version=version,
        system=load_prompt(version),
        messages=(ChatMessage(role="user", content=user),),
    )


def build_explain_prompt(version: str, code: str, analysis: CodeAnalysis) -> Prompt:
    """Prompt for explaining `code` (which must already be redacted)."""
    return _code_prompt(version, code, analysis)


def build_optimize_prompt(version: str, code: str, analysis: CodeAnalysis) -> Prompt:
    """Prompt for an optimized version of `code` (which must already be redacted)."""
    return _code_prompt(version, code, analysis)


def build_repair_prompt(prompt: Prompt, previous_output: str, errors: Sequence[str]) -> Prompt:
    """Follow-up asking the model to fix its previous output, listing validation errors."""
    error_list = "\n".join(f"- {error}" for error in errors)
    feedback = (
        "Your previous answer failed validation:\n"
        f"{error_list}\n\n"
        "Return a corrected JSON object that follows every rule and the schema."
    )
    return Prompt(
        version=prompt.version,
        system=prompt.system,
        messages=(
            *prompt.messages,
            ChatMessage(role="assistant", content=previous_output[:MAX_REPAIR_ECHO_CHARS]),
            ChatMessage(role="user", content=feedback),
        ),
    )
