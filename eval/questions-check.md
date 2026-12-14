# Evaluation questions: check sheet (E1)

> [!IMPORTANT]
> **What to do:** for each question, open the page(s) and check that the quote is there and
> that the expected answer is right and complete. Tick **one** box by changing `[ ]` to `[x]`;
> if something is wrong, say what after "needs a fix:". Then fill in the [Result](#result).

The questions are in `eval/questions.json`; this sheet adds the quote each answer was checked against.

## Single fact (10)

---

### q01. What does json.dumps return?

**Expected answer:** A str: it serializes obj to a JSON formatted string.

- Page: https://docs.python.org/3/library/json.html

    > Serialize obj to a JSON formatted str using this conversion table.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q02. In which Python version was the tomllib module added?

**Expected answer:** Python 3.11 (with support for TOML 1.0.0).

- Page: https://docs.python.org/3/library/tomllib.html

    > Added in version 3.11: The module was added with support for TOML 1.0.0.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q03. What is the default relative tolerance (rel_tol) of math.isclose?

**Expected answer:** 1e-09.

- Page: https://docs.python.org/3/library/math.html

    > math.isclose(a, b, \*, rel_tol=1e-09, abs_tol=0.0)

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q04. What is the default timeout of subprocess.run?

**Expected answer:** None: no timeout.

- Page: https://docs.python.org/3/library/subprocess.html

    > timeout=None

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q05. What happens by default when one of the awaitables passed to asyncio.gather raises an exception?

**Expected answer:** With return_exceptions False (the default), the first raised exception is immediately propagated to the task that awaits on gather(); the other awaitables are not cancelled and continue to run.

- Page: https://docs.python.org/3/library/asyncio-task.html

    > If return_exceptions is False (default), the first raised exception is immediately propagated to the task that awaits on gather(). Other awaitables in the aws sequence won't be cancelled and will continue to run.

- [ ] ✅ **Correct**
- [x] ❌ **Needs a fix:** answer is incomplete. The next sentence on the page says the other awaitables **are not cancelled and keep running**. Add it: "…propagated to the task that awaits on gather(); the other awaitables are not cancelled and continue to run." Also finish the cut-off quote ("…the task that awaits on gather()").
    - **Fixed** on 13-12-2026: the expected answer and the quote now include that the other awaitables are not cancelled and continue to run.

---

### q06. Which filesystem paths does pathlib.PurePosixPath represent?

**Expected answer:** Non-Windows filesystem paths (it is a subclass of PurePath).

- Page: https://docs.python.org/3/library/pathlib.html

    > A subclass of PurePath, this path flavour represents non-Windows filesystem paths

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q07. What does the HTML <iframe> element represent?

**Expected answer:** A nested browsing context: it embeds another document into the current one.

- Page: https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/iframe

    > The <iframe> HTML element represents a nested browsing context, embedding another document into the current one.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q08. What does Promise.all() take as input and what does it return?

**Expected answer:** It takes an iterable of promises and returns a single Promise.

- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Promise

    > Promise.all() Takes an iterable of promises as input and returns a single Promise.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q09. Which HTTP request methods are only conditionally cacheable, and under what condition?

**Expected answer:** POST and PATCH, only when the response has explicit freshness information and a matching Content-Location header.

- Page: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Methods

    > POST and PATCH are cacheable when responses explicitly include freshness information and a matching Content-Location header.

- [ ] ✅ **Correct**
- [x] ❌ **Needs a fix:** the page adds a second condition: "…explicitly include freshness information **and a matching Content-Location header**." Fix the answer to "POST and PATCH, only when the response has explicit freshness information and a matching Content-Location header", and reword the question to "Which HTTP request methods are only conditionally cacheable, and under what condition?". Extend the quote to the full sentence.
    - **Fixed** on 13-12-2026: the question, the expected answer and the quote now use the full sentence, with the Content-Location condition.

---

### q10. What is the object that a JavaScript WeakRef refers to called?

**Expected answer:** Its target or referent.

- Page: https://devdocs.io/javascript/global_objects/weakref

    > A WeakRef object contains a weak reference to an object, which is called its target or referent.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

## Multi-source: two different sites (6)

---

### q11. How do you parse a JSON string into a value in Python and in JavaScript?

**Expected answer:** Python: json.loads deserializes a str, bytes or bytearray containing a JSON document to a Python object. JavaScript: JSON.parse() parses a piece of string text as JSON.

- Page: https://docs.python.org/3/library/json.html
    > deserialize s (a str, bytes or bytearray instance containing a JSON document) to a Python obj
- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON

    > JSON.parse() Parse a piece of string text as JSON

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q12. How do you turn a value into a JSON string in Python and in JavaScript?

**Expected answer:** Python: json.dumps serializes obj to a JSON formatted str. JavaScript: JSON.stringify() returns a JSON string corresponding to the value.

- Page: https://docs.python.org/3/library/json.html
    > Serialize obj to a JSON formatted str using this conversion table.
- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON

    > JSON.stringify() Return a JSON string corresponding to the specified value

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q13. What is the JavaScript counterpart of Python's asyncio.gather, and how do the two compare?

**Expected answer:** asyncio.gather runs awaitable objects concurrently and aggregates their results; Promise.all() takes an iterable of promises and returns a single Promise that fulfills when all of them fulfill and rejects when any rejects.

- Page: https://docs.python.org/3/library/asyncio-task.html
    > Run awaitable objects in the aws sequence concurrently.
- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Promise

    > Promise.all() Takes an iterable of promises as input and returns a single Promise.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q14. What does the HTTP status code 429 mean, and which member of Python's http.HTTPStatus represents it?

**Expected answer:** 429 Too Many Requests: the user has sent too many requests in a given amount of time (rate limiting). In Python it is HTTPStatus.TOO_MANY_REQUESTS.

- Page: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status
    > 429 Too Many Requests The user has sent too many requests in a given amount of time (rate limiting).
- Page: https://docs.python.org/3/library/http.html

    > | 429 | TOO_MANY_REQUESTS |

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q15. How do you percent-encode a string for use in a URL in Python and in JavaScript?

**Expected answer:** Python: urllib.parse.quote replaces special characters using the %xx escape. JavaScript: encodeURIComponent() encodes a URI component.

- Page: https://docs.python.org/3/library/urllib.parse.html
    > Replace special characters in string using the %xx escape.
- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/encodeURIComponent

    > encodeURIComponent()

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q16. How do you create a weak reference to an object in Python and in JavaScript?

**Expected answer:** Python: weakref.ref(object[, callback]) returns a weak reference to the object. JavaScript: a WeakRef object holds a weak reference to its target (referent) without preventing it from being garbage-collected.

- Page: https://docs.python.org/3/library/weakref.html
    > class weakref.ref(object[, callback]) Return a weak reference to object.
- Page: https://devdocs.io/javascript/global_objects/weakref

    > A WeakRef object contains a weak reference to an object, which is called its target or referent.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

## Multi-hop: two or three facts chained (8)

> **Rewritten on 13-12-2026** so every chain crosses pages, and **fixed on 14-12-2026**:
> q19, q20, q21 and q23 now ask for every step of the chain; q17, q18, q20, q21 and q24
> have new or longer quotes. Please check these 8 again.

---

### q17. json.loads raises an error when the input is not valid JSON; what is that error's base class, and what is the base class of that one?

**Expected answer:** json.loads raises json.JSONDecodeError, a subclass of ValueError; ValueError is a subclass of Exception.

- Page: https://docs.python.org/3/library/json.html
    > exception json.JSONDecodeError(msg, doc, pos) Subclass of ValueError
- Page: https://docs.python.org/3/builtins/exceptions.html

    > exception Exception All built-in, non-system-exiting exceptions are derived from this class.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q18. asyncio.create_task returns an object whose class inherits from another asyncio class; is that base class thread-safe?

**Expected answer:** It returns an asyncio.Task, which inherits from Future; an asyncio.Future is not thread-safe.

- Page: https://docs.python.org/3/library/asyncio-task.html
    > Wrap the coro coroutine into a Task and schedule its execution. Return the Task object.
- Page: https://docs.python.org/3/library/asyncio-task.html
    > asyncio.Task inherits from Future
- Page: https://docs.python.org/3/library/asyncio-future.html

    > A Future represents an eventual result of an asynchronous operation. Not thread-safe.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q19. Which exception does statistics.median raise when the data is empty, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** statistics.StatisticsError, a subclass of ValueError; ValueError is raised when an operation or function receives an argument that has the right type but an inappropriate value.

- Page: https://docs.python.org/3/library/statistics.html
    > If data is empty, StatisticsError is raised.
- Page: https://docs.python.org/3/library/statistics.html
    > Subclass of ValueError for statistics-related exceptions.
- Page: https://docs.python.org/3/builtins/exceptions.html

    > Raised when an operation or function receives an argument that has the right type but an inappropriate value

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q20. Which exception is raised when you assign to a field of a frozen dataclass, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** dataclasses.FrozenInstanceError, a subclass of AttributeError; AttributeError is raised when an attribute reference or assignment fails.

- Page: https://docs.python.org/3/library/dataclasses.html
    > Raised when an implicitly defined **setattr**() or **delattr**() is called on a dataclass which was defined with frozen=True. It is a subclass of AttributeError.
- Page: https://docs.python.org/3/builtins/exceptions.html

    > Raised when an attribute reference (see Attribute references) or assignment fails.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q21. Which exception does asyncio.Barrier raise when the barrier is broken or reset, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** asyncio.BrokenBarrierError, a subclass of RuntimeError; RuntimeError is raised when an error is detected that does not fall in any of the other categories.

- Page: https://docs.python.org/3/library/asyncio-sync.html
    > This exception, a subclass of RuntimeError, is raised when the Barrier object is reset or broken.
- Page: https://docs.python.org/3/builtins/exceptions.html

    > Raised when an error is detected that doesn’t fall in any of the other categories.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q22. Since Python 3.11, which exception does asyncio.wait_for raise on a timeout, and what is that built-in exception raised for?

**Expected answer:** TimeoutError (instead of asyncio.TimeoutError); TimeoutError is raised when a system function timed out at the system level (errno ETIMEDOUT).

- Page: https://docs.python.org/3/library/asyncio-task.html
    > Changed in version 3.11: Raises TimeoutError instead of asyncio.TimeoutError.
- Page: https://docs.python.org/3/builtins/exceptions.html

    > Raised when a system function timed out at the system level. Corresponds to errno ETIMEDOUT.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q23. ssl.SSLWantReadError is a subclass of which ssl exception, which built-in exception is that one a subtype of, and when is that built-in exception raised?

**Expected answer:** SSLWantReadError subclasses ssl.SSLError, a subtype of OSError; OSError is raised when a system function returns a system-related error, including I/O failures such as file not found or disk full.

- Page: https://docs.python.org/3/library/ssl.html
    > A subclass of SSLError raised by a non-blocking SSL socket
- Page: https://docs.python.org/3/library/ssl.html
    > This error is a subtype of OSError.
- Page: https://docs.python.org/3/builtins/exceptions.html

    > This exception is raised when a system function returns a system-related error

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q24. When all the promises given to Promise.any() reject, what does it reject with, and which object is that error a subclass of?

**Expected answer:** An AggregateError containing an array of the rejection reasons; AggregateError is a subclass of Error.

- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Promise
    > It rejects when all of the input's promises reject (including when an empty iterable is passed), with an AggregateError containing an array of rejection reasons.
- Page: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/AggregateError

    > AggregateError is a subclass of Error.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

## Listing (2)

---

### q25. List the synchronization primitives that asyncio provides.

**Expected answer:** Lock, Event, Condition, Semaphore, BoundedSemaphore and Barrier.

- Page: https://docs.python.org/3/library/asyncio-sync.html

    > class asyncio.BoundedSemaphore(value=1) A bounded semaphore

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q26. Which exceptions does the pickle module define?

**Expected answer:** Three: pickle.PickleError (the base class), pickle.PicklingError and pickle.UnpicklingError.

- Page: https://docs.python.org/3/library/pickle.html

    > The pickle module defines three exceptions: exception pickle.PickleError

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

## Unanswerable: must be refused (4)

---

### q27. What is the capital of France?

**Expected answer:** Refuse: not in the documentation.

- No page: the right answer is a refusal.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q28. How do I configure autoscaling for a Kubernetes deployment?

**Expected answer:** Refuse: Kubernetes is not in the crawled documentation.

- No page: the right answer is a refusal.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q29. What is the Rust equivalent of Python's asyncio.gather?

**Expected answer:** Refuse: Rust is not in the crawled documentation.

- No page: the right answer is a refusal.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

### q30. Which new syntax did Python 4.0 introduce?

**Expected answer:** Refuse: the documentation has no Python 4.0.

- No page: the right answer is a refusal.

- [x] ✅ **Correct**
- [ ] ❌ **Needs a fix:**

---

## Result

| Category     | Questions | ✅ Correct | ❌ Needs a fix |
| ------------ | --------- | ---------- | -------------- |
| Single fact  | 10        | 8          | 2 (q05, q09)   |
| Multi-source | 6         | 6          | 0              |
| Multi-hop    | 8         | 8          | 0              |
| Listing      | 2         | 2          | 0              |
| Unanswerable | 4         | 4          | 0              |
| **Total**    | **30**    | **28**     | **2**          |

Checked by: **Raef Krayem** on **14-12-2026**
