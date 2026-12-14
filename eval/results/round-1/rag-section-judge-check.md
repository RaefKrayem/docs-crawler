# Judge check: Evaluation: mode rag, chunker section

> [!IMPORTANT]
> **What to do:** for each answer, read the expected answer and the answer the system
> gave, decide yourself whether it is correct, then tick **Agree** if the judge decided
> the same, or **Disagree** and say why. Then fill in the [Result](#result).

---

### q17 (multi_hop). json.loads raises an error when the input is not valid JSON; what is that error's base class, and what is the base class of that one?

**Expected answer:** json.loads raises json.JSONDecodeError, a subclass of ValueError; ValueError is a subclass of Exception.

**System's answer:** The error raised when data is not valid JSON is JSONDecodeError. This exception is a subclass of ValueError.

**Judge:** ❌ wrong: The answer is missing the base class of ValueError (Exception).

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q19 (multi_hop). Which exception does statistics.median raise when the data is empty, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** statistics.StatisticsError, a subclass of ValueError; ValueError is raised when an operation or function receives an argument that has the right type but an inappropriate value.

**System's answer:** The statistics.median function raises a StatisticsError if the data is empty. statistics.StatisticsError is defined as a subclass of ValueError.

**Judge:** ❌ wrong: The answer is missing the explanation of when ValueError is raised.

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q20 (multi_hop). Which exception is raised when you assign to a field of a frozen dataclass, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** dataclasses.FrozenInstanceError, a subclass of AttributeError; AttributeError is raised when an attribute reference or assignment fails.

**System's answer:** Assigning to a field of a frozen dataclass generates an exception. This specific error is the FrozenInstanceError. The FrozenInstanceError is a subclass of AttributeError.

**Judge:** ❌ wrong: The answer omits when the built-in AttributeError is raised.

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q21 (multi_hop). Which exception does asyncio.Barrier raise when the barrier is broken or reset, which built-in exception does it subclass, and when is that built-in exception raised?

**Expected answer:** asyncio.BrokenBarrierError, a subclass of RuntimeError; RuntimeError is raised when an error is detected that does not fall in any of the other categories.

**System's answer:** The asyncio.Barrier raises a BrokenBarrierError if the barrier is broken or reset while a task is waiting. This exception is a subclass of RuntimeError.

**Judge:** ❌ wrong: The answer omits the condition under which RuntimeError is raised (when an error is detected that does not fall in any of the other categories).

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q22 (multi_hop). Since Python 3.11, which exception does asyncio.wait_for raise on a timeout, and what is that built-in exception raised for?

**Expected answer:** TimeoutError (instead of asyncio.TimeoutError); TimeoutError is raised when a system function timed out at the system level (errno ETIMEDOUT).

**System's answer:** Since Python 3.11, asyncio.wait_for raises TimeoutError instead of asyncio.TimeoutError. The built-in concurrent.futures.TimeoutError is a deprecated alias of TimeoutError.

**Judge:** ❌ wrong: The answer fails to state that TimeoutError is raised when a system function timed out at the system level (errno ETIMEDOUT), which is a key fact in the expected answer.

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q01 (single_fact). What does json.dumps return?

**Expected answer:** A str: it serializes obj to a JSON formatted string.

**System's answer:** The function serializes an object to a JSON formatted string. "Serialize obj to a JSON formatted str using this conversion table." It returns the string representation of the Python data hierarchy. "json.dumps(x) '[1, \"simple\", \"list\"]'"

**Judge:** ✅ correct: all key facts present

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q12 (multi_source). How do you turn a value into a JSON string in Python and in JavaScript?

**Expected answer:** Python: json.dumps serializes obj to a JSON formatted str. JavaScript: JSON.stringify() returns a JSON string corresponding to the value.

**System's answer:** In Python, the standard module json can take data hierarchies and convert them to string representations. You view an object's JSON string representation using the dumps() function. For example, calling json.dumps on a list returns a string like '[1, "simple", "list"]'. In JavaScript, you use JSON.stringify() to serialize arbitrary data types to JSON. Calling JSON.stringify(data) produces a JSON string from the provided object.

**Judge:** ✅ correct: all key facts present

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q18 (multi_hop). asyncio.create_task returns an object whose class inherits from another asyncio class; is that base class thread-safe?

**Expected answer:** It returns an asyncio.Task, which inherits from Future; an asyncio.Future is not thread-safe.

**System's answer:** The object returned by create_task is an asyncio.Task, which inherits from Future. The base class Future is explicitly described as not thread-safe. Similarly, the Task class itself is also noted as not thread-safe.

**Judge:** ✅ correct: all key facts present

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q25 (listing). List the synchronization primitives that asyncio provides.

**Expected answer:** Lock, Event, Condition, Semaphore, BoundedSemaphore and Barrier.

**System's answer:** asyncio provides the following basic synchronization primitives: Lock, Event, Condition, Semaphore, BoundedSemaphore, and Barrier.

**Judge:** ✅ correct: all key facts present

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

### q02 (single_fact). In which Python version was the tomllib module added?

**Expected answer:** Python 3.11 (with support for TOML 1.0.0).

**System's answer:** The tomllib module was added in Python version 3.11. This addition is also noted in the What's New section for that release.

**Judge:** ✅ correct: all key facts present

- [x] 👍 **Agree**
- [ ] 👎 **Disagree**, because:

---

## Result

Agreed with the judge on 10 of 10 answers.

Checked by: Raef Krayem on 14-12-2026
