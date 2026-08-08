# Contributing

## Development Setup

```bash
# Clone the repository
git clone https://github.com/Akhil-Chaturvedi/KiCad-EDA-MCP.git
cd KiCad-EDA-MCP

# Install in editable mode with dev dependencies
pip install -e ".[dev]"
```

## Running Tests

```bash
# Run the full test suite
pytest

# Run a specific test file
pytest tests/test_quality_gates.py

# Run with verbose output
pytest -v
```

Tests use `pytest` with `pytest-asyncio` (async mode is auto). Test files
live in `tests/`. The test suite does not require a running KiCad instance —
tests use mocked backends and pure-math calculations.

## Code Style

The project uses `ruff` for linting and formatting:

```bash
# Check for issues
ruff check src/

# Auto-fix fixable issues
ruff check --fix src/

# Format
ruff format src/
```

Configuration is in `pyproject.toml` under `[tool.ruff]`:

- Line length: 100 characters
- Target: Python 3.11+
- Rules: E, F, W, I (isort), UP (pyupgrade), B (bugbear), SIM (simplify)

Type checking uses `mypy`:

```bash
mypy src/
```

## Architecture

The server has four layers:

```
MCP Client (stdio/HTTP)
       |
    server.py  (transport, tool/resource/prompt dispatch)
       |
    framework.py  (@router/@tool decorators, JSON schema gen, mutation gating)
       |
    tools/*.py  (22 routers, each with an OPERATIONS dict)
       |
    backends/    (IPC, CLI, SWIG, library_utils)
```

### Adding a new router

1. Create `src/kicad_mcp/tools/my_router.py`.
2. Define an `OPERATIONS` dict mapping operation names to descriptions.
3. Register with the `@router` decorator:

```python
from ..framework import ok, router

OPERATIONS = {
    "my_op": "Do something. Params: foo, bar.",
}

@router("kicad_my_router", "Description of the router.", OPERATIONS)
async def kicad_my_router(operation: str, foo: str = "", bar: int = 0) -> dict:
    if operation == "my_op":
        return ok({"result": ...}, message="Done")
    return error(f"Unknown operation: {operation}")
```

4. Add the module name to the import list in `server.py` (`_import_all_tools`).
5. Add the router to a toolset in `tool_registry.py` (`TOOLSETS` dict).
6. If the router needs an external dependency, add it to `deps.py`
   (`TOOLSET_DEPS`).

### Mutation safety

All write operations must:

- Check `config.ENABLE_MUTATIONS` via `check_mutation_allowed()`.
- Support `dry_run=true` to preview without writing.
- Return structured `{ok, message, error, data}` dicts.

### Result helpers

Use `ok()` and `error()` from `framework.py` for all return values. Never
return raw dicts or raise exceptions for expected error conditions.

## Project Structure

```
src/kicad_mcp/
    __main__.py          CLI entry point
    server.py            MCP server setup, transport runners
    framework.py         @router/@tool/@resource/@prompt decorators
    config.py            All configuration constants and env vars
    tool_registry.py     Toolset/profile/dynamic-mode management
    deps.py              Clone-on-demand dependency management
    resources_prompts.py MCP resources and prompts
    tools/               One file per router (22 files)
    backends/            IPC, CLI, SWIG, library_utils backends
    connection/          KiCad process management, instance discovery
    routing/             Freerouting integration (DSN, SES, API client)
    serializers/         Board item serialization for IPC API
    utils/               Geometry, units, validation, TTL cache
```
