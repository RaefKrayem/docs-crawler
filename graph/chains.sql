-- Are the 3 example chains of graph/ontology.md connected? One row per hop: the edge, and
-- how many chunks prove it (0 = the hop is missing). Run after entity resolution:
--   docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < graph/chains.sql
WITH hop(chain, step, type, src_key, dst_key) AS (
    VALUES
        (1, 1, 'RAISES', 'python:json.loads', 'python:json.JSONDecodeError'),
        (1, 2, 'INHERITS_FROM', 'python:json.JSONDecodeError', 'python:ValueError'),
        (2, 1, 'RETURNS', 'python:asyncio.create_task', 'python:asyncio.Task'),
        (2, 2, 'INHERITS_FROM', 'python:asyncio.Task', 'python:asyncio.Future'),
        (3, 1, 'USES_CONCEPT', 'python:asyncio.gather', 'concept:concurrency'),
        (3, 2, 'USES_CONCEPT', 'javascript:Promise.all', 'concept:concurrency')
)
SELECT hop.chain, hop.step, hop.src_key, hop.type, hop.dst_key, count(evidence.id) AS proofs
FROM hop
LEFT JOIN kg_node src ON src.key = hop.src_key
LEFT JOIN kg_node dst ON dst.key = hop.dst_key
LEFT JOIN kg_edge edge
    ON edge.type = hop.type AND edge.src_id = src.id AND edge.dst_id = dst.id
LEFT JOIN kg_evidence evidence ON evidence.edge_id = edge.id
GROUP BY hop.chain, hop.step, hop.src_key, hop.type, hop.dst_key
ORDER BY hop.chain, hop.step;
