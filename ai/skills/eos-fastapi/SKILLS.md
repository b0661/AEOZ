---
name: eos-fastapi
description: EOS-specific FastAPI application architecture and runtime conventions. Use when changing the EOS FastAPI application, server startup, lifespan, middleware, routers, dependencies, application state, deployment or server tests. Complements the upstream FastAPI library skill.
---

# EOS FastAPI Integration

This skill defines how to use FastAPI within the EOS application.

It complements `ai/skills/libraries/fastapi/SKILL.md`. The upstream skill describes general FastAPI
best practices; this skill defines the EOS-specific architecture and constraints.

Project rules in `AGENTS.md` and the relevant project skills take precedence over generic library
ecommendations.

## 1. Application architecture

The EOS REST server is implemented in:

- `src/akkudoktoreos/server/eos.py`: Main FastAPI application and server lifecycle.
- `src/akkudoktoreos/server/rest/`: REST routers and API-specific functionality.
- `src/akkudoktoreos/server/server.py`: Server-related operating system functionality.
- `src/akkudoktoreos/server/retentionmanager.py`: Periodic background tasks.
- `src/akkudoktoreos/server/rest/error.py`: EOS problem details and exception handlers.

Follow the existing architecture.

- Keep endpoint implementations in dedicated routers under `server/rest/` when appropriate.
- Avoid adding unrelated business logic to the main server module.
- Keep HTTP-specific concerns in the REST layer.
- Keep domain logic in the appropriate EOS domain modules.
- Reuse existing EOS services, registries, configuration and singletons.
- Do not introduce parallel implementations of existing EOS functionality.
- Avoid unnecessary application-level abstractions and middleware.

Load the `rest-api` skill when adding or modifying REST endpoints.

## 2. Application startup and lifecycle

**Always start EOS through `run_eos()`.**

The supported application entrypoint is:

`akkudoktoreos.server.eos:run_eos`

Run EOS normally with:

```bash
uv run python -m akkudoktoreos.server.eos
```

The `main()` function in `server/eos.py` delegates to `run_eos()`.

Do not start EOS by directly importing its `app` through the generic FastAPI CLI:

```bash
fastapi dev
fastapi run
```

Do not configure the generic FastAPI CLI entrypoint as the production startup mechanism.

The distinction is important because `run_eos()` performs essential initialization before starting Uvicorn:

1. Initializes the EOS configuration.
2. Applies server configuration defaults.
3. Configures logging.
4. Sets data directory permissions.
5. Drops root privileges when configured.
6. Publishes the effective server port.
7. Initializes EOS singletons.
8. Waits for the server port to become available.
9. Starts Uvicorn with the configured server settings.

Bypassing this lifecycle can cause incorrect server configuration, missing initialization and security problems.

### Application lifespan

The FastAPI application defines its lifecycle through `lifespan()`.

Use the lifespan mechanism for application-wide startup and shutdown operations.

The current lifecycle:

- Initializes configuration when necessary.
- Initializes EOS singletons.
- Loads persisted state.
- Creates the `RetentionManager`.
- Registers periodic maintenance tasks.
- Starts the manager's asynchronous task.
- Cancels and awaits the task during shutdown.
- Saves EOS state before termination.

When changing the lifecycle:

- Preserve initialization ordering.
- Ensure background tasks are stopped cleanly.
- Ensure persisted state is saved during shutdown.
- Avoid starting duplicate maintenance tasks.
- Handle cancellation correctly.
- Do not move initialization into module-level import side effects.

The lifespan also supports Uvicorn's reload process, where a new worker process imports the application independently.

## 3. Process model and concurrency

**EOS currently requires a single application worker.**

Do not configure multiple Uvicorn workers.

EOS maintains process-local state, including:

- Configuration instances.
- EOS singletons.
- Measurement and prediction providers.
- Database access.
- Energy management state.
- Retention and maintenance tasks.

Multiple application workers would create independent instances of these components.

A configuration update in one process would not automatically propagate to another. Background maintenance tasks could also execute multiple times.

Do not introduce multi-worker deployment without an explicit architectural change addressing:

- Shared configuration state.
- Singleton ownership.
- Database concurrency.
- Background task ownership.
- Energy management execution coordination.
- Inter-process synchronization.

A single Uvicorn process is the supported application model.

Uvicorn's development reload functionality is separate from multi-worker deployment. Preserve the existing lifecycle handling when using reload.

## 4. Configuration

EOS configuration is managed through its existing configuration subsystem.

Use the established interfaces:

- `get_config()`
- `ConfigEOS`
- `SettingsEOS`

Do not introduce independent configuration instances or use FastAPI application state as an alternative configuration store.

Follow these rules:

- Read configuration through the existing EOS configuration interfaces.
- Apply changes through the configuration management methods.
- Preserve validation and persistence behavior.
- Do not silently introduce new defaults.
- Respect configuration callbacks and tracking.
- Keep configuration changes consistent with the existing application lifecycle.

Load `application-configuration` when modifying configuration models or persistence behavior.

## 5. Pydantic integration

**Never import Pydantic directly in EOS application code.**

Import all Pydantic names through:

```python
from akkudoktoreos.core.pydantic import BaseModel, Field
```

This applies to:

- Request models.
- Response models.
- Validation.
- Fields and validators.
- Type adapters.
- Pydantic settings.
- Tests.

The module `akkudoktoreos.core.pydantic` is the project's central Pydantic integration boundary.

If a required name is missing, add it to the central module's imports and `__all__`.

The architecture test `pydantic-import` enforces this requirement.

When using examples from the upstream FastAPI skill, adapt their Pydantic imports accordingly.

## 6. API contracts and response models

EOS REST endpoints are public interfaces.

Define explicit response contracts whenever the response structure is known.

Prefer:

- Typed response models.
- Explicit return annotations.
- Existing EOS response models.
- Restrictive response models for data containing internal fields.

**Important:** An unrestricted `dict` return annotation does not filter dictionary keys.

Do not assume that declaring `dict` as a return type prevents sensitive or internal fields from being serialized.

When filtering is required, use a restrictive response model or explicitly construct the public response.

Preserve existing API compatibility, including deprecated fields and established response formats.

Do not change public API schemas unnecessarily.

## 7. Error handling

EOS uses RFC 7807 problem details.

The implementation is in:

`src/akkudoktoreos/server/rest/error.py`

Use:

- `EOSProblem` for EOS application errors.
- `register_problem_handlers()` to register the application exception handlers.

Never introduce FastAPI `HTTPException` for new EOS application errors.

Follow the `rest-api` skill for:

- HTTP status codes.
- Problem titles and details.
- Exception chaining.
- Logging of unexpected errors.
- Error response tests.

Unexpected exceptions should be handled by the registered application handlers rather than being caught indiscriminately.

## 8. Background tasks and resource management

EOS uses `RetentionManager` for recurring background work.

Register application-wide recurring tasks through the existing manager rather than introducing independent scheduling loops.

Consider:

- Application startup and shutdown.
- Cancellation and cleanup.
- Configuration-dependent intervals.
- Duplicate execution.
- Resource ownership.
- Persistence requirements.

Do not use FastAPI `BackgroundTasks` as a replacement for persistent or recurring EOS maintenance operations.

FastAPI background tasks may be appropriate for short-lived, request-associated work that does not require the EOS maintenance lifecycle.

## 9. Asynchronous operations

Follow the upstream FastAPI guidance on synchronous and asynchronous path operations.

Additionally:

- Reuse existing asynchronous EOS interfaces.
- Do not block the event loop with synchronous database or long-running operations.
- Do not start unmanaged background threads or processes from endpoints.
- Avoid executing optimization runs concurrently without using the existing energy management coordination mechanisms.
- Preserve the existing asynchronous persistence and shutdown behavior.

## 10. Testing

Use the existing EOS testing conventions.

When testing REST endpoints:

- Reuse the production router and application where appropriate.
- Register `register_problem_handlers()` when constructing an independent FastAPI application.
- Test response status codes and response contracts.
- Test RFC 7807 error responses.
- Test configuration changes and their persistence where relevant.
- Test asynchronous behavior and resource cleanup.
- Avoid depending on the user's actual configuration or data directories.

For server integration tests, follow the existing `eos_server` marker and server fixtures.

Do not create tests that assume multiple application workers are supported.

Load the `testing` skill when adding or changing tests.

## 11. Deployment and infrastructure

EOS is designed for local, self-hosted operation.

Use the existing EOS server startup mechanism and deployment configuration.

Do not assume that generic FastAPI deployment recommendations apply to EOS.

In particular:

- Do not recommend FastAPI Cloud as an EOS deployment target.
- Do not bypass `run_eos()` when starting the application.
- Do not introduce multiple application workers.
- Preserve configured host and port behavior.
- Preserve privilege dropping and data directory permissions.
- Preserve container port publication and health checks.
- Respect the existing EOS and EOSdash deployment architecture.

Do not introduce additional deployment platforms or infrastructure dependencies without an explicit architectural requirement.

## 12. Applying upstream FastAPI guidance

The upstream FastAPI skill remains the primary reference for framework functionality.

Use it for:

- Dependency injection.
- Request parameter declarations.
- Routing.
- Response serialization.
- Streaming.
- OpenAPI.
- Middleware.
- Framework-specific testing techniques.

However, always adapt its examples to EOS conventions.

Examples:

| Upstream recommendation | EOS adaptation |
|---|---|
| Import `BaseModel` from `pydantic` | Import from `akkudoktoreos.core.pydantic` |
| Start with `fastapi dev` | Use the EOS startup mechanism |
| Configure a generic FastAPI CLI entrypoint | Use `run_eos()` |
| Use unrestricted dictionary responses | Define explicit public response contracts |
| Use generic exception handling | Use `EOSProblem` |
| Deploy multiple workers when appropriate | Use one application worker |
| Introduce independent background scheduling | Use `RetentionManager` |

When a generic FastAPI recommendation conflicts with EOS architecture, follow the EOS-specific convention.
