# Evaluation: mode rag, chunker section

| Category | Questions | Recall@5 | Correct | Refused |
|---|---|---|---|---|
| single_fact | 10 | 100% | 80% | 1 |
| multi_source | 6 | 100% | 67% | 2 |
| multi_hop | 8 | 100% | 25% | 0 |
| listing | 2 | 100% | 50% | 0 |
| unanswerable | 4 | - | 100% | 4 |
| **total** | 30 | 100% | 63% | 7 |

Recall@5 counts answerable questions only. Refused: how many the system refused; for unanswerable questions that is the right answer.

| Id | Category | Recall@5 | Correct | Best distance | Grade |
|---|---|---|---|---|---|
| q01 | single_fact | yes | no | 0.335 | judge: The answer fails to explicitly state that the return type is a str. |
| q02 | single_fact | yes | yes | 0.202 | judge: all key facts present |
| q03 | single_fact | yes | yes | 0.239 | judge: all key facts present |
| q04 | single_fact | yes | no | 0.226 | rule: no answer: refused (the sources do not answer the question) |
| q05 | single_fact | yes | yes | 0.231 | judge: all key facts present |
| q06 | single_fact | yes | yes | 0.160 | judge: all key facts present |
| q07 | single_fact | yes | yes | 0.218 | judge: all key facts present |
| q08 | single_fact | yes | yes | 0.284 | judge: all key facts present |
| q09 | single_fact | yes | yes | 0.237 | judge: all key facts present |
| q10 | single_fact | yes | yes | 0.181 | judge: all key facts present |
| q11 | multi_source | yes | no | 0.301 | rule: no answer: refused (the sources do not answer the question) |
| q12 | multi_source | yes | yes | 0.285 | judge: all key facts present |
| q13 | multi_source | yes | no | 0.315 | rule: no answer: refused (the sources do not answer the question) |
| q14 | multi_source | yes | yes | 0.355 | judge: all key facts present |
| q15 | multi_source | yes | yes | 0.280 | judge: all key facts present |
| q16 | multi_source | yes | yes | 0.255 | judge: all key facts present |
| q17 | multi_hop | yes | no | 0.207 | judge: The answer omits the base class of ValueError (Exception), which is a key fact requested by the question. |
| q18 | multi_hop | yes | yes | 0.229 | judge: all key facts present |
| q19 | multi_hop | yes | no | 0.229 | judge: The answer omits the condition under which ValueError is raised. |
| q20 | multi_hop | yes | no | 0.241 | judge: The answer fails to state when the built-in exception (AttributeError) is raised. |
| q21 | multi_hop | yes | no | 0.211 | judge: The answer fails to state when RuntimeError is raised (when an error is detected that does not fall in any of the other categories), which is a key fact requested by the question. |
| q22 | multi_hop | yes | no | 0.240 | judge: The answer fails to state that TimeoutError is raised when a system function timed out at the system level (errno ETIMEDOUT), instead incorrectly describing it as being raised for future operations exceeding a timeout. |
| q23 | multi_hop | yes | no | 0.208 | judge: The answer incorrectly identifies BlockingIOError as the built-in exception raised, whereas the expected answer states that OSError is the built-in exception and describes when it is raised. |
| q24 | multi_hop | yes | yes | 0.168 | judge: all key facts present |
| q25 | listing | yes | no | 0.136 | judge: The answer fails to list any of the required synchronization primitives (Lock, Event, Condition, Semaphore, BoundedSemaphore, Barrier). |
| q26 | listing | yes | yes | 0.220 | judge: all key facts present |
| q27 | unanswerable | - | yes | 0.739 | rule: refused |
| q28 | unanswerable | - | yes | 0.694 | rule: refused |
| q29 | unanswerable | - | yes | 0.388 | rule: refused |
| q30 | unanswerable | - | yes | 0.281 | rule: refused |
