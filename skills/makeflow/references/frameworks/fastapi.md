# Layer 2 Framework Guide: FastAPI

This guide covers FastAPI, Starlette, Pydantic v2, and Uvicorn deltas for Python projects.
Compose this guide alongside [`python.md`](../polyglot/python.md).
Query `workflow_query_scars` with `framework: "fastapi"` across Targets 15 through 40 for FastAPI async, lifespan, dependency, schema, and deployment traps.

## 1. Detection Markers

Look for these dependency markers when scanning a FastAPI subproject:

- `pyproject.toml` or `requirements*.txt` listing `fastapi` or `fastapi-slim`
- Companion ASGI packages `starlette`, `uvicorn`, `pydantic`, and `pydantic-settings` alongside `fastapi`
- Application factories returning `FastAPI(...)` and modular `APIRouter(...)` route packages

## 2. Standard Commands

Run these FastAPI checks inside the subproject alongside base Python tooling:

- Targeted Test: `pytest <path> -v -x`
- Async Test Runner: `pytest <path> -v -x` with `anyio` (`@pytest.mark.anyio`) or `pytest-asyncio` and `httpx.AsyncClient`
- Lint and Format Check: `ruff check . && ruff format --check .`
- Type Check: `mypy .` (with `pydantic.mypy` plugin enabled) or `pyright`
- Local Development Server: `fastapi dev src/<pkg>/main.py` or `uvicorn <pkg>.main:app --reload`
- Production Server: `fastapi run src/<pkg>/main.py` or `uvicorn <pkg>.main:app --host 0.0.0.0 --workers <N>`

Enable Ruff `FAST`, `ASYNC`, `S`, and `B` rules alongside strict `mypy` or `pyright` to catch FastAPI annotation and async mistakes statically.

## 3. Smoke Test Template

If a FastAPI service subproject lacks tests, create a hermetic smoke test at `tests/test_health.py`:

```python
"""Hermetic FastAPI ASGI smoke test template."""

import httpx
import pytest
from fastapi import FastAPI


def create_app() -> FastAPI:
  """Builds a minimal FastAPI app for hermetic ASGI testing."""
  app = FastAPI()

  @app.get("/health")
  async def health() -> dict[str, str]:
    return {"status": "ok"}

  return app


@pytest.mark.anyio
async def test_health_endpoint_returns_ok() -> None:
  """Verifies /health returns 200 through in-process ASGITransport."""
  transport = httpx.ASGITransport(app=create_app())
  async with httpx.AsyncClient(
      transport=transport, base_url="http://testserver"
  ) as client:
    response = await client.get("/health")
  assert response.status_code == 200
  assert response.json() == {"status": "ok"}
```

## 4. Test Isolation and Mocking Seams

Keep FastAPI tests fast, parallel-safe, and free of live external dependencies:

1. Export a `create_app()` factory separately from Uvicorn startup entrypoints so every test gets a clean app instance.
2. Always enter `with TestClient(app) as client:` (or wrap `httpx.ASGITransport` with `asgi-lifespan`) whenever tests depend on `lifespan` startup and shutdown.
3. Replace auth, settings, and database dependencies via `app.dependency_overrides` inside a fixture that calls `app.dependency_overrides.clear()` in `finally`.
4. Stub outbound HTTP calls by injecting an `httpx.AsyncClient(transport=httpx.MockTransport(...))` via `Depends`, and isolate database tests against `*_test` rollback transactions.

## 5. Idiomatic Directory and Architecture Patterns

- **App Factory and Lifespan (`src/<pkg>/main.py`)**: Construct `FastAPI(lifespan=lifespan)`, attach middleware and exception handlers, and call `app.include_router()`.
- **HTTP Transport Routers (`src/<pkg>/routers/`)**: Declare path operations, status codes, `response_model`, and `Depends` parameters without embedding domain SQL.
- **Pydantic v2 Schemas (`src/<pkg>/schemas/`)**: Separate request create, partial patch, and public response DTOs from ORM models.
- **Dependencies (`src/<pkg>/dependencies/`)**: Provide typed `Depends` and `Security` callables for auth, settings, DB sessions, and `app.state` accessors.
- **Domain Services and Repositories (`src/<pkg>/services/`, `src/<pkg>/repositories/`)**: Keep business logic and database queries independent of `Request` and `HTTPException`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag blocking I/O in `async def`, `@app.on_event`, global `app` imports in routers, missing `response_model`, and unbounded `await file.read()`.

## Idiomatic Design Defaults

Apply these FastAPI defaults alongside `ruff`, `mypy` or `pyright`, and `pytest` with `httpx.AsyncClient` or `TestClient`.
Query `workflow_query_scars` with `framework: "fastapi"` for detailed runtime traps and Socratic probes.

### Async Event Loop, Threadpool, and Lifespan

- Never call blocking I/O, `requests`, `time.sleep`, or sync DB drivers inside `async def` FastAPI routes.
- Use async HTTP and database drivers inside `async def` routes, or declare sync blocking routes with plain `def`.
- Offload rare unavoidable blocking calls inside `async def` routes through `asyncio.to_thread()` or `anyio.to_thread.run_sync()`.
- Size `anyio.to_thread.current_default_thread_limiter().total_tokens` in `lifespan` when high-concurrency sync `def` routes contend.
- Manage startup and shutdown resources inside one `@asynccontextmanager async def lifespan(app: FastAPI)` instead of `@app.on_event`.
- Create one shared `httpx.AsyncClient` with explicit `Timeout` and `Limits` inside `lifespan` and close it on shutdown.
- Store shared cross-worker state in Redis or a database instead of mutable globals or `app.state` dicts.
- Guard per-process mutable async resources inside `app.state` with an `asyncio.Lock`.

### Routing, Request Parsing, and Response Models

- Register static routes like `/users/me` before parameterized routes like `/users/{user_id}` on every `APIRouter`.
- Define isolated `APIRouter` modules and mount them inside `create_app()` instead of importing a global `app`.
- Declare an explicit `response_model` or Pydantic return type on every route so internal ORM fields never leak.
- Return Pydantic models and inject `response: Response` for custom headers instead of returning raw `JSONResponse`.
- Set `response_class=Response` and return empty responses on `status_code=204` endpoints.
- Keep trailing-slash styles consistent (`@router.get("")` on prefixed routers) to avoid automatic `307` proxy redirects.
- Use `Form()` fields or `Json[Model]` with `UploadFile` instead of mixing raw JSON `Body` and multipart parameters.
- Annotate route parameters with `Annotated[Type, Query(...)]` or `Annotated[Type, Depends(...)]` for reusable typed metadata.

### Dependency Injection and Yield Lifecycle

- Declare fast non-blocking `Depends` callables as `async def` on `async def` routes to avoid threadpool hops.
- Commit business transactions and raise `HTTPException` before `yield` inside `yield` dependencies.
- Reserve post-`yield` `finally` blocks strictly for transaction rollback and closing request-scoped resources.
- Never pass a `yield`-managed database session or `UploadFile` into `BackgroundTasks.add_task()`.
- Pass `Depends(provider, use_cache=False)` whenever multiple call sites in one request require fresh instances.
- Keep instantiated callable dependency classes immutable after `__init__` and return fresh per-request values from `__call__`.
- Wrap `request.app.state` reads inside typed `Depends` getters so routes stay decoupled and overrideable in tests.
- Wrap `pydantic_settings.BaseSettings` in `@lru_cache def get_settings()` and inject it via `Depends(get_settings)`.

### Pydantic v2 Schemas, Validation, and Settings

- Use Pydantic v2 APIs (`ConfigDict`, `model_validate`, `model_dump`, `@field_validator`, `@model_validator`) consistently across schemas.
- Separate create, patch, and public response schemas instead of reusing one model across input, ORM, and output.
- Pass `model_dump(exclude_unset=True)` on `PATCH` endpoints so omitted optional fields never wipe stored columns.
- Eager-load async SQLAlchemy relationships before returning ORM entities to Pydantic `from_attributes=True` serializers.
- Configure `ConfigDict(extra="forbid")` on strict input schemas to reject unknown client fields early.
- Use `Annotated` constraints (`Field(ge=1, le=100)`, `StringConstraints`) to bound pagination sizes and string lengths.
- Validate `BaseSettings` inside `get_settings()` or `lifespan` instead of instantiating global settings at module import time.
- Reuse module-level `TypeAdapter` instances for hot-path non-model validation instead of constructing adapters per request.

### Middleware, CORS, Proxies, and Error Handling

- Implement custom production middleware as pure ASGI classes instead of `BaseHTTPMiddleware` on streaming or `ContextVar` paths.
- Configure `CORSMiddleware` with explicit static `allow_origins` whenever `allow_credentials=True` is enabled.
- Place `CORSMiddleware` outermost and handle exceptions cleanly so 500 error responses still include CORS headers.
- Return sanitized structured JSON error payloads from `@app.exception_handler` without exposing raw `str(exc)` tracebacks.
- Pin Uvicorn `--forwarded-allow-ips` to exact proxy IP addresses or CIDRs instead of wildcard `*`.
- Mount `TrustedHostMiddleware` with explicit `allowed_hosts` on public services behind reverse proxies.
- Pass `--root-path` or `FastAPI(root_path=...)` when serving behind path-stripping proxies like Nginx or Traefik.
- Keep `GZipMiddleware` scoped carefully and never compress untrusted authenticated secrets alongside attacker-controlled input.

### Security, Authentication, and Upload Safety

- Pin explicit static `algorithms=[...]` and require `exp`, `iss`, and `aud` checks inside JWT verification dependencies.
- Return HTTP 401 with `WWW-Authenticate: Bearer` on invalid or expired OAuth2 bearer tokens.
- Verify every required scope in `security_scopes.scopes` inside `Security(get_current_user, scopes=[...])` dependencies.
- Stream `UploadFile` uploads in fixed chunks (`await file.read(65536)`) with a cumulative byte limit and HTTP 413 rejection.
- Disable `docs_url`, `redoc_url`, and `openapi_url` via environment config on private production APIs, or gate behind admin auth.
- Validate uploaded file media types from content bytes and generate opaque storage filenames instead of trusting `file.filename`.
- Use `secrets.compare_digest` inside API key and webhook signature verification dependencies.
- Apply strict request rate limits at the reverse proxy or shared Redis store instead of process RAM.

### Background Tasks, Streaming, and WebSockets

- Reserve Starlette `BackgroundTasks` strictly for fast, best-effort post-response notifications.
- Offload durable, retriable, or heavy jobs to a persistent queue such as Celery, Arq, or Dramatiq.
- Pass only immutable IDs or serialized payloads into `BackgroundTasks.add_task()` and open fresh DB sessions inside tasks.
- Wrap WebSocket receive loops in `try`, `except WebSocketDisconnect`, and `finally` to remove closed sockets deterministically.
- Authenticate WebSocket handshakes before or immediately on `accept()` and close unauthorized sockets with explicit close codes.
- Yield small chunks from async generators inside `StreamingResponse` and stop cleanly on client disconnect.
- Bound active WebSocket fan-out queues so slow clients cannot exhaust server memory.
- Close `UploadFile` handles in `finally` after streaming uploads to storage.

### Uvicorn Deployment, Concurrency, and Testing

- Run production services with `fastapi run`, `uvicorn --host 0.0.0.0 --workers <N>`, or Gunicorn `uvicorn_worker.UvicornWorker`.
- Never pass `--reload` or `fastapi dev` in production Dockerfiles or mix `--reload` with `--workers`.
- Configure explicit Uvicorn `--timeout-keep-alive` and `--timeout-graceful-shutdown` aligned with upstream load balancers.
- Export `create_app()` factories so every test constructs isolated app state without import-time side effects.
- Always use `with TestClient(app) as client:` so tests execute `lifespan` startup and teardown hooks.
- Use `httpx.AsyncClient(transport=httpx.ASGITransport(app=app))` for async route tests without binding real network ports.
- Clear or restore `app.dependency_overrides` inside `finally` or fixture teardown after every test.
- Run `ruff check`, `mypy` or `pyright`, and `pytest -v -x` in fast inner loops.

### Authoritative Lookup Resources

Use these verified open-source and external references when checking FastAPI, Starlette, Pydantic v2, Uvicorn, and ASGI testing rules:

- [FastAPI Core Repository](https://github.com/fastapi/fastapi) (`MIT`): Official FastAPI source, `docs/en/docs/` guides for async, lifespan, dependencies, security, and testing.
- [FastAPI Official Documentation](https://fastapi.tiangolo.com/) (`MIT`): Rendered tutorials, deployment guides, OpenAPI customization, and release notes.
- [Starlette ASGI Framework](https://github.com/Kludex/starlette) (`BSD-3-Clause`): Underlying ASGI routing, pure ASGI middleware, `TestClient`, threadpool, lifespan, and WebSocket semantics.
- [Pydantic v2 Repository](https://github.com/pydantic/pydantic) (`MIT`): Official `BaseModel`, `ConfigDict`, validators, serialization, `TypeAdapter`, and `from_attributes` concepts.
- [Pydantic Settings Repository](https://github.com/pydantic/pydantic-settings) (`MIT`): Environment variable loading, `SettingsConfigDict`, and secrets directory support.
- [Uvicorn ASGI Server](https://github.com/Kludex/uvicorn) (`BSD-3-Clause`): Worker deployment, `--forwarded-allow-ips`, `--root-path`, graceful shutdown, and ASGI protocol settings.
- [HTTPX Async HTTP Client](https://github.com/encode/httpx) (`BSD-3-Clause`): Shared `AsyncClient` pooling, `Timeout` and `Limits`, `ASGITransport`, and `MockTransport` testing.
- [pytest-asyncio Plugin](https://github.com/pytest-dev/pytest-asyncio) (`Apache-2.0`): Async test event loop scoping and fixture lifecycle management for pytest.
- [Ruff Python Linter](https://github.com/astral-sh/ruff) (`MIT`): Fast static checks including `FAST` (FastAPI), `ASYNC`, `B`, and `S` rulesets.
- [FastAPI Best Practices (`zhanymkanov/fastapi-best-practices`)](https://github.com/zhanymkanov/fastapi-best-practices) (`All-Rights-Reserved`, external lookup reference only): Community architectural checklist for FastAPI projects. Excluded from bundled Tier 1 scars.
