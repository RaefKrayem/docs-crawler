# Evaluation: mode rag, chunker window

| Category | Questions | Recall@5 | Correct | Refused |
|---|---|---|---|---|
| single_fact | 10 | 100% | 90% | 1 |
| multi_source | 6 | 100% | 50% | 1 |
| multi_hop | 8 | 100% | 12% | 0 |
| listing | 2 | 100% | 100% | 0 |
| unanswerable | 4 | - | 100% | 4 |
| **total** | 30 | 100% | 63% | 6 |

Recall@5 counts answerable questions only. Refused: how many the system refused; for unanswerable questions that is the right answer.

| Id | Category | Recall@5 | Correct | Best distance | Grade |
|---|---|---|---|---|---|
| q01 | single_fact | yes | yes | 0.318 | judge: all key facts present |
| q02 | single_fact | yes | yes | 0.214 | judge: all key facts present |
| q03 | single_fact | yes | yes | 0.175 | judge: all key facts present |
| q04 | single_fact | yes | no | 0.287 | rule: no answer: refused (the sources do not answer the question) |
| q05 | single_fact | yes | yes | 0.216 | judge: all key facts present |
| q06 | single_fact | yes | yes | 0.175 | judge: all key facts present |
| q07 | single_fact | yes | yes | 0.272 | judge: all key facts present |
| q08 | single_fact | yes | yes | 0.276 | judge: all key facts present |
| q09 | single_fact | yes | yes | 0.242 | judge: all key facts present |
| q10 | single_fact | yes | yes | 0.207 | judge: all key facts present |
| q11 | multi_source | yes | no | 0.319 | rule: no answer: refused (the sources do not answer the question) |
| q12 | multi_source | yes | no | 0.294 | judge: The answer fails to name the specific Python function 'json.dumps' required by the expected answer. |
| q13 | multi_source | yes | no | 0.298 | judge: The answer fails to identify Promise.all() as the JavaScript counterpart and does not compare their behaviors regarding aggregation of results or rejection handling. |
| q14 | multi_source | yes | yes | 0.365 | judge: all key facts present |
| q15 | multi_source | yes | yes | 0.287 | judge: all key facts present |
| q16 | multi_source | yes | yes | 0.255 | judge: all key facts present |
| q17 | multi_hop | yes | no | 0.290 | judge: The answer is missing the base class of ValueError (Exception). |
| q18 | multi_hop | yes | no | 0.255 | judge: The answer fails to explicitly state that Task inherits from Future, which is a key fact in the expected answer chain. |
| q19 | multi_hop | yes | no | 0.245 | judge: The answer is missing the fact that StatisticsError subclasses ValueError and when ValueError is raised. |
| q20 | multi_hop | yes | no | 0.285 | judge: The answer fails to state when AttributeError is raised (when an attribute reference or assignment fails), which is a key fact in the expected answer. |
| q21 | multi_hop | yes | no | 0.203 | judge: The answer fails to state when RuntimeError is raised (when an error is detected that does not fall in any of the other categories). |
| q22 | multi_hop | yes | no | 0.231 | judge: The answer incorrectly states that TimeoutError is raised when a future operation exceeds the given timeout, whereas the expected answer specifies it is raised when a system function timed out at the system level (errno ETIMEDOUT). |
| q23 | multi_hop | yes | no | 0.178 | judge: The answer incorrectly identifies BlockingIOError as the subclass of OSError being raised, whereas the expected answer states that OSError itself is raised when a system function returns a system-related error. |
| q24 | multi_hop | yes | yes | 0.265 | judge: all key facts present |
| q25 | listing | yes | yes | 0.165 | judge: all key facts present |
| q26 | listing | yes | yes | 0.218 | judge: all key facts present |
| q27 | unanswerable | - | yes | 0.755 | rule: refused |
| q28 | unanswerable | - | yes | 0.712 | rule: refused |
| q29 | unanswerable | - | yes | 0.354 | rule: refused |
| q30 | unanswerable | - | yes | 0.288 | rule: refused |
