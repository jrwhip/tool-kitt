---
stack: python
title: Python
apply_to: "**/*.py"
---

## Python

Applies to Python source (`*.py`). Modern Python (3.10 and later) is the
standard here. Code that follows older patterns is a finding even when
it works. Where the project's own `AGENTS.md` or `CLAUDE.md` is more
specific, the project wins.

Severity: **Important** marks code that is wrong, unsafe, or breaks a
non-negotiable rule. **Nit** marks a convention miss. Report the rule's
severity unless the context clearly changes it.

### Correctness and safety

- Important: `subprocess` called with `shell=True`, or with a command
  built by string formatting. Pass a list of arguments.
- Important: a bare `except:`, or `except Exception:` that swallows the
  error without re-raising or logging it with context. Catch the
  specific exceptions the code can handle.
- Important: a mutable default argument (`def f(items=[])`,
  `def f(opts={})`). Default to `None` and create the value inside.
- Important: a synchronous SDK or HTTP client called inside `async def`
  (for example `Anthropic` instead of `AsyncAnthropic`, `requests`
  instead of an async client), or `asyncio.run()` called from code that
  already runs in an event loop.
- Important: a script entry point without an
  `if __name__ == "__main__":` guard.

### Types

- Important: a new or changed function signature without parameter and
  return type hints, or a class attribute without a type.
- Nit: `Union[X, Y]` or `Optional[X]` instead of `X | Y` / `X | None`;
  `List[str]`, `Dict[...]` instead of `list[str]`, `dict[...]`.
- Nit: `Any` with no comment saying why it cannot be avoided.

### Standard library usage

- Important: `os.path` functions (`join`, `exists`, `makedirs`) in new
  or changed code. Use `pathlib.Path`.
- Important: `print()` used for diagnostics in library or service code.
  Use the `logging` module; `print()` is for user-facing CLI output.
- Nit: f-strings inside `logging` calls. Use `%s` arguments so
  formatting is lazy.
- Nit: `logging.basicConfig()` outside the program's entry point.
- Nit: string concatenation, `.format()` or `%` formatting outside
  logging calls. Use f-strings.
- Nit: imports not grouped standard library, third party, then local.

### AI integrations

- Important: any import of LangChain, LangGraph or LlamaIndex. Use the
  provider SDKs directly (`anthropic`, `anthropic[bedrock]`,
  `anthropic[vertex]`, `pinecone`, `boto3`, `google-genai`).

### Packaging and environments

- Important: a new `setup.py` or `setup.cfg` as the project definition,
  or `requirements.txt` used as the dependency definition instead of
  `pyproject.toml` (a `requirements.txt` used as a pinned lock file is
  fine).
- Important: instructions or scripts that install packages globally
  (`sudo pip install`, `pip install` outside a virtual environment).
- Nit: a package directory without `__init__.py` in a `src/` layout.

### FastAPI services (when the project uses FastAPI)

- Important: request or response bodies without Pydantic models.
- Important: a synchronous client or other blocking I/O inside an
  `async def` route; it blocks the event loop.
- Nit: startup and shutdown work in `@app.on_event` instead of a
  `lifespan` handler.

### Tests

- Important: a standard check or existing test deleted, skipped or
  weakened to make a change pass.
- Nit: new tests written as `unittest.TestCase` classes with
  `self.assertEqual`. Use plain `test_` functions, `assert`, and pytest
  fixtures.
- Nit: SDK clients mocked at the HTTP layer instead of with
  `MagicMock(spec=...)` / `AsyncMock` at the client boundary.
- Nit: `@pytest.mark.asyncio` on every test where `asyncio_mode =
  "auto"` would do.

Deep review is done by the kitt Python pack's perfectionist reviewer
agent (`kitt-python-perfectionist-reviewer`), which reads the full
reference set. These rules are the checkable subset for automated code
review.
