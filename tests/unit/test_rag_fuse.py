from pytest import approx

from docs_crawler.rag.search import RRF_K, fuse


def test_a_chunk_in_both_lists_beats_the_top_of_one_list() -> None:
    keyword, vector = [1, 2], [3, 2]
    assert fuse(keyword, vector)[0][0] == 2


def test_the_score_sums_one_over_k_plus_rank_for_each_list() -> None:
    scores = dict(fuse([1, 2], [2]))
    assert scores[1] == approx(1 / (RRF_K + 1))
    assert scores[2] == approx(1 / (RRF_K + 2) + 1 / (RRF_K + 1))


def test_equal_scores_are_ordered_by_chunk_id() -> None:
    assert [chunk_id for chunk_id, _ in fuse([9], [4])] == [4, 9]


def test_one_list_alone_keeps_its_order() -> None:
    assert [chunk_id for chunk_id, _ in fuse([5, 3, 8], [])] == [5, 3, 8]
