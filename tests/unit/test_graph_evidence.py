"""Which evidence chunks a graph answer is given: every hop gets its turn."""

from docs_crawler.graph.retrieval import Fact, Proof, evidence_chunks


def fact(edge_id: int, depth: int, *, wanted: bool = True, chain: bool = True) -> Fact:
    return Fact(edge_id, depth, wanted, chain, (edge_id,))


def proof(edge_id: int, chunk_id: int, distance: float = 0.3, strength: int = 9) -> Proof:
    return Proof(edge_id, chunk_id, f"https://example.test/{chunk_id}", "span", strength, distance)


def test_the_hops_take_turns_so_the_last_hop_is_cited() -> None:
    facts = [fact(1, 1), fact(2, 1), fact(3, 1), fact(4, 2), fact(5, 3)]
    proofs = [proof(1, 10), proof(2, 20), proof(3, 30), proof(4, 40), proof(5, 50)]
    assert evidence_chunks(facts, proofs, limit=3) == [10, 40, 50]
    assert evidence_chunks(facts, proofs, limit=5) == [10, 40, 50, 20, 30]


def test_a_chunk_already_chosen_does_not_use_up_its_hops_turn() -> None:
    facts = [fact(1, 1), fact(2, 2), fact(3, 2)]
    proofs = [proof(1, 10), proof(2, 10), proof(3, 30)]  # chunk 10 proves facts 1 and 2
    assert evidence_chunks(facts, proofs, limit=2) == [10, 30]


def test_within_a_hop_the_chunk_closest_to_the_question_comes_first() -> None:
    facts = [fact(1, 1), fact(2, 1)]
    proofs = [proof(1, 10, distance=0.6), proof(2, 20, distance=0.2)]
    assert evidence_chunks(facts, proofs, limit=1) == [20]


def test_a_forward_chain_beats_a_closer_chunk_reached_backwards() -> None:
    facts = [fact(1, 1, chain=False), fact(2, 1)]
    proofs = [proof(1, 10, distance=0.1), proof(2, 20, distance=0.6)]
    assert evidence_chunks(facts, proofs, limit=1) == [20]


def test_the_strongest_proof_of_a_fact_is_its_chunk() -> None:
    facts = [fact(1, 1)]
    proofs = [proof(1, 10), proof(1, 11)]  # _proofs gives them strongest first
    assert evidence_chunks(facts, proofs, limit=1) == [10]
