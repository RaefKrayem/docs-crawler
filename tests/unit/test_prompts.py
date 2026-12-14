from importlib.resources import files

import pytest

from docs_crawler.graph.prompt import SYSTEM_PROMPT as EXTRACT_PROMPT
from docs_crawler.graph.retrieval import QUESTION_PROMPT
from docs_crawler.prompts import load_prompt
from docs_crawler.rag.answer import GRAPH_SYSTEM_PROMPT, MAX_QUOTE_WORDS, SYSTEM_PROMPT


def test_every_prompt_file_is_used_and_filled() -> None:
    names = sorted(
        f.name for f in files("docs_crawler.prompts").iterdir() if f.name.endswith(".v1.md")
    )
    assert names == [
        "answer-graph-rules.v1.md",
        "answer.v1.md",
        "extract.v1.md",
        "graph-question.v1.md",
        "judge.v1.md",
    ]
    for prompt in (EXTRACT_PROMPT, QUESTION_PROMPT, SYSTEM_PROMPT, GRAPH_SYSTEM_PROMPT):
        assert "${" not in prompt


def test_the_answer_prompt_states_the_limit_the_citation_check_uses() -> None:
    assert f"at most {MAX_QUOTE_WORDS} words" in SYSTEM_PROMPT


def test_graph_mode_adds_its_rules_after_the_answer_rules() -> None:
    assert GRAPH_SYSTEM_PROMPT.startswith(SYSTEM_PROMPT)
    assert "Graph facts" in GRAPH_SYSTEM_PROMPT.removeprefix(SYSTEM_PROMPT)


def test_a_placeholder_with_no_value_fails_instead_of_reaching_the_model() -> None:
    with pytest.raises(KeyError, match="max_quote_words"):
        load_prompt("answer.v1.md")
