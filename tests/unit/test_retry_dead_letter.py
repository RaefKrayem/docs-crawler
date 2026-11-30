import pytest

from docs_crawler.retry_dead_letter import parse_args


def test_the_dead_letter_id_is_read() -> None:
    assert parse_args(["7"]).dead_letter_id == 7


@pytest.mark.parametrize("argv", [[], ["seven"], ["1", "2"]])
def test_a_missing_or_bad_id_is_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv)
