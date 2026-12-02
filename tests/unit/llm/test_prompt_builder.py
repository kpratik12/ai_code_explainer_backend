import json

import pytest

from app.analysis.js_analyzer import JavaScriptAnalyzer
from app.llm.prompt_builder import (
    PromptNotFoundError,
    analysis_facts,
    build_explain_prompt,
    build_optimize_prompt,
    build_repair_prompt,
    load_prompt,
    number_lines,
)

CODE = "const a = 1;\nconsole.log(a);\n"
ANALYSIS = JavaScriptAnalyzer().analyze(CODE)


def test_explain_prompt_wraps_numbered_code_and_json_facts() -> None:
    prompt = build_explain_prompt("explain.v1", CODE, ANALYSIS)

    user = prompt.messages[0].content
    assert prompt.version == "explain.v1"
    assert "<analysis>" in user
    assert '<code language="javascript">\n   1 | const a = 1;\n   2 | console.log(a);' in user
    assert user.endswith("</code>")
    assert prompt.system == load_prompt("explain.v1")


def test_optimize_prompt_uses_its_own_system_prompt_and_the_same_data_blocks() -> None:
    prompt = build_optimize_prompt("optimize.v1", CODE, ANALYSIS)

    user = prompt.messages[0].content
    assert prompt.system == load_prompt("optimize.v1")
    assert prompt.system != load_prompt("explain.v1")
    assert user == build_explain_prompt("explain.v1", CODE, ANALYSIS).messages[0].content


def test_analysis_facts_lists_segments_definitions_and_calls() -> None:
    facts = json.loads(analysis_facts(ANALYSIS))

    assert [segment["id"] for segment in facts["segments"]] == ["seg_1", "seg_2"]
    assert facts["calls"] == ["console.log"]
    assert {"name": "a", "kind": "variable"} in facts["definitions"]


def test_number_lines_right_aligns_numbers() -> None:
    assert number_lines("a\nb") == "   1 | a\n   2 | b"


def test_repair_prompt_appends_previous_answer_and_errors() -> None:
    prompt = build_explain_prompt("explain.v1", CODE, ANALYSIS)

    repair = build_repair_prompt(prompt, '{"bad": true}', ["Sentence 1 has no segment_ids."])

    roles = [message.role for message in repair.messages]
    assert roles == ["user", "assistant", "user"]
    assert repair.messages[1].content == '{"bad": true}'
    assert "- Sentence 1 has no segment_ids." in repair.messages[2].content


@pytest.mark.parametrize("version", ["explain.v999", "../secrets", "explain"])
def test_load_prompt_rejects_unknown_or_unsafe_versions(version: str) -> None:
    with pytest.raises(PromptNotFoundError):
        load_prompt(version)
