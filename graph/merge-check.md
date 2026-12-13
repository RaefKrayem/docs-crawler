# Entity resolution: hand check of 20 merges (G2)

> [!IMPORTANT]
> **What to do:** for each merge below, decide whether the name as written in the docs
> really means the node it was joined to. Tick **one** box by changing `[ ]` to `[x]`;
> for a wrong merge, add a few words after "because:". Then fill in the table in
> [Result](#result) at the end.

The merge log (`kg_merge`) holds 4,082 rule-2 merges and 10,970 rule-1 merges. This is a random sample: 12 rule-2 merges (the looser rule, which the spec says to include) and 8 rule-1 merges, drawn by `md5(id || 'g2-check')` so the same sample can be drawn again.

## Part 1: rule 2, a short name joined to its full name (12)

The short name was found on its module's page, or in a chunk that names that module.

---

### 1. `MaildirMessage` → `mailbox.MaildirMessage`

_Class · rule 2 · page: docs.python.org/3/library/mailbox.html_

> Python docs · mailbox — Manipulate mailboxes in various formats · Message objects > MaildirMessage objects | Resulting state | mboxMessage or MMDFMessage state | | --- | --- | | “cur” subd…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 2. `parse_args` → `argparse.ArgumentParser.parse_args`

_Function · rule 2 · page: docs.python.org/3/library/argparse.html_

> Python docs · argparse — Parser for command-line options, arguments and subcommands · The parse_args() method > Argument abbreviations (prefix matching) ### Argument abbreviations (prefix ma…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 3. `starmap_async` → `multiprocessing.pool.Pool.starmap_async`

_Function · rule 2 · page: docs.python.org/3/library/multiprocessing.html_

> …e an iterable of [(1,2), (3, 4)] results in [func(1,2), func(3,4)]. Added in version 3.3. starmap_async(func, iterable[, chunksize[, callback[, error_callback]]]) A combination of starmap() and…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 4. `accumulate` → `itertools.accumulate`

_Function · rule 2 · page: docs.python.org/3/library/itertools.html_

> …fficient looping | Iterator | Arguments | Results | Example | | --- | --- | --- | --- | | accumulate() | p [,func] | p0, p0+p1, p0+p1+p2, … | accumulate([1,2,3,4,5]) → 1 3 6 10 15 | | batche…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 5. `Connection` → `sqlite3.Connection`

_Class · rule 2 · page: docs.python.org/3/library/sqlite3.html_

> …ded text, for example a table of Czech-English dictionary entries. Assuming we now have a Connection instance con connected to this database, we can decode the Latin-2 encoded text using thi…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 6. `PureWindowsPath` → `pathlib.PureWindowsPath`

_Class · rule 2 · page: docs.python.org/3/library/pathlib.html_

> …-folding semantics: ```python3 >>> PurePosixPath('foo') == PurePosixPath('FOO') False >>> PureWindowsPath('foo') == PureWindowsPath('FOO') True >>> PureWindowsPath('FOO') in { PureWindowsPath('fo…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 7. `InterpreterPoolExecutor` → `concurrent.futures.InterpreterPoolExecutor`

_Class · rule 2 · page: docs.python.org/3/library/concurrent.futures.html_

> Python docs · concurrent.futures — Launching parallel tasks · InterpreterPoolExecutor The executor may replace uncaught exceptions from initializer with ExecutionFailed. Other…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 8. `fmean` → `statistics.fmean`

_Function · rule 2 · page: docs.python.org/3/library/statistics.html_

> … central location | | | | --- | --- | | mean() | Arithmetic mean (“average”) of data. | | fmean() | Fast, floating-point arithmetic mean, with optional weighting. | | geometric_mean() |…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 9. `ParseResult` → `urllib.parse.ParseResult`

_Class · rule 2 · page: docs.python.org/3/whatsnew/3.2.html_

> ….parse >>> urllib.parse.urlparse('http://[dead:beef:cafe:5417:affe:8FA3:deaf:feed]/foo/') ParseResult(scheme='http', netloc='[dead:beef:cafe:5417:affe:8FA3:deaf:feed]', path='/foo/', params='…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 10. `DistributionFinder` → `importlib.metadata.DistributionFinder`

_Class · rule 2 · page: docs.python.org/3/library/importlib.metadata.html_

> …try points. For this custom importer to provide metadata, it would also need to implement DistributionFinder: ```python3 from importlib.metadata import DistributionFinder class DatabaseImporter(Dist…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 11. `east_asian_width` → `unicodedata.east_asian_width`

_Function · rule 2 · page: docs.python.org/3/library/unicodedata.html_

> …mbining class of a character | | decomposition(chr) | Character decomposition mapping | | east_asian_width(chr) | East Asian width of a character | | extended_pictographic(chr) | Check if a charac…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 12. `LogRecord` → `logging.LogRecord`

_Class · rule 2 · page: docs.python.org/3/library/logging.html_

> …ur loggers. logging.setLogRecordFactory(factory) Set a callable which is used to create a LogRecord. Parameters: factory – The factory callable to be used to instantiate a log record. Added…

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

## Part 2: rule 1, the same name written differently (8)

The name as written and the node's name give the same key (case, `()`, plural).

---

### 13. `PyUnicode_IS_READY()` → `PyUnicode_IS_READY`

_Function · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 14. `start symbol Py_eval_input` → `start symbol py_eval_input`

_Concept · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 15. `logging.Logger.warning()` → `logging.Logger.warning`

_Function · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 16. `RegExp literals` → `regexp literal`

_Concept · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 17. `CPython encoding optimization` → `cpython encoding optimization`

_Concept · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 18. `Format Units` → `format unit`

_Concept · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 19. `traceback.walk_stack()` → `traceback.walk_stack`

_Function · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

### 20. `datetime.astimezone()` → `datetime.astimezone`

_Function · rule 1_

- [x] ✅ **Correct**
- [ ] ❌ **Wrong**, because:

---

## Result

| Part      | Merges | ✅ Correct | ❌ Wrong |
| --------- | ------ | ---------- | -------- |
| Rule 2    | 12     | 12         | 0        |
| Rule 1    | 8      | 8          | 0        |
| **Total** | **20** | **20**     | **0**    |

Checked by: **Raef Krayem** on **13-12-2026**
