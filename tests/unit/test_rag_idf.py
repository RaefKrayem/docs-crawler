from docs_crawler.rag.search import idf


def test_a_rarer_word_weighs_more() -> None:
    assert idf(20_000, 22) > idf(20_000, 1_000) > idf(20_000, 12_000)


def test_a_word_in_every_chunk_still_weighs_a_little() -> None:
    assert 0 < idf(100, 100) < 0.01


def test_counts_from_different_moments_never_give_a_bad_weight() -> None:
    assert idf(10, 12) == idf(10, 10)
