"""Testsite site fields: none. Its pages are generated and have no structure worth keeping."""


def extract_site_fields(html: str, url: str) -> dict[str, str]:
    """Return no fields; `html` and `url` are accepted so every extractor has one signature."""
    return {}
