"""The prompt templates: one file per prompt, its version in the name (answer.v1.md).

A template marks the values code fills in as ${name}: lists taken from the ontology, so
the prompt and the checks cannot drift apart, and limits the checks also use. A prompt
whose text changes gets a new file (answer.v2.md), so a result can always be tied to the
prompt that made it.
"""

from importlib.resources import files
from string import Template


def load_prompt(name: str, **values: object) -> str:
    """The template `name` with its placeholders filled. A placeholder with no value
    raises KeyError, so a prompt never reaches the model half filled."""
    text = files(__package__).joinpath(name).read_text(encoding="utf-8")
    return Template(text).substitute(values)
