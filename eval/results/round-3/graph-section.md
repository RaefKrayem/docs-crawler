# Evaluation: mode graph, chunker section

| Category | Questions | Recall@5 | Correct | Refused |
|---|---|---|---|---|
| single_fact | 10 | 90% | 80% | 1 |
| multi_source | 6 | 100% | 67% | 1 |
| multi_hop | 8 | 100% | 88% | 0 |
| listing | 2 | 50% | 100% | 0 |
| unanswerable | 4 | - | 100% | 4 |
| **total** | 30 | 92% | 83% | 6 |

Recall@5 counts answerable questions only. Refused: how many the system refused; for unanswerable questions that is the right answer.

| Id | Category | Recall@5 | Correct | Best distance | Grade |
|---|---|---|---|---|---|
| q01 | single_fact | yes | yes | 0.335 | judge: all key facts present |
| q02 | single_fact | yes | yes | 0.202 | judge: all key facts present |
| q03 | single_fact | yes | yes | 0.239 | judge: all key facts present |
| q04 | single_fact | yes | no | 0.226 | rule: no answer: refused (the sources do not answer the question) |
| q05 | single_fact | yes | yes | 0.231 | judge: all key facts present |
| q06 | single_fact | yes | yes | 0.160 | judge: all key facts present |
| q07 | single_fact | yes | yes | 0.218 | judge: all key facts present |
| q08 | single_fact | yes | yes | 0.284 | judge: all key facts present |
| q09 | single_fact | no | no | 0.237 | judge: The answer omits the specific condition required for conditional cacheability (explicit freshness information and a matching Content-Location header). |
| q10 | single_fact | yes | yes | 0.181 | judge: all key facts present |
| q11 | multi_source | yes | yes | 0.301 | judge: all key facts present |
| q12 | multi_source | yes | yes | 0.285 | judge: all key facts present |
| q13 | multi_source | yes | yes | 0.315 | judge: all key facts present |
| q14 | multi_source | yes | no | 0.355 | rule: no answer: refused (the sources do not answer the question) |
| q15 | multi_source | yes | yes | 0.280 | judge: all key facts present |
| q16 | multi_source | yes | no | 0.255 | judge: The Python answer is missing the specific function name 'weakref.ref' and its signature. |
| q17 | multi_hop | yes | yes | 0.207 | judge: all key facts present |
| q18 | multi_hop | yes | yes | 0.229 | judge: all key facts present |
| q19 | multi_hop | yes | yes | 0.229 | judge: all key facts present |
| q20 | multi_hop | yes | yes | 0.241 | judge: all key facts present |
| q21 | multi_hop | yes | no | 0.211 | judge: The answer fails to state when RuntimeError is raised (when an error is detected that does not fall in any of the other categories). |
| q22 | multi_hop | yes | yes | 0.240 | judge: all key facts present |
| q23 | multi_hop | yes | yes | 0.208 | judge: all key facts present |
| q24 | multi_hop | yes | yes | 0.168 | judge: all key facts present |
| q25 | listing | yes | yes | 0.136 | judge: all key facts present |
| q26 | listing | no | yes | 0.220 | judge: all key facts present |
| q27 | unanswerable | - | yes | 0.739 | rule: refused |
| q28 | unanswerable | - | yes | 0.694 | rule: refused |
| q29 | unanswerable | - | yes | 0.388 | rule: refused |
| q30 | unanswerable | - | yes | 0.281 | rule: refused |
