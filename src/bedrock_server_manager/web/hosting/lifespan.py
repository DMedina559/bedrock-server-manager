"""Own application startup and shutdown for the ASGI lifespan."""

import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ...context import AppContext
from .runtime import WebRuntime


def application_lifespan(context: AppContext, runtime: WebRuntime | None):
    """Bind runtime transitions to application lifecycle completion."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        previous = runtime.previous_restart if runtime is not None else None
        try:
            await context.startup()
        except BaseException as error:
            if (
                previous is not None
                and context._diagnostics is not None
                and context._diagnostics.accepting
            ):
                context._diagnostics.record(
                    "runtime",
                    "runtime_restart",
                    started=previous.started_monotonic,
                    error=error,
                    owner=previous.reason,
                    operation_id=previous.restart_id,
                    code="runtime_restart_failed",
                )
            raise
        try:
            if (
                previous is not None
                and context._diagnostics is not None
                and context._diagnostics.accepting
            ):
                context._diagnostics.record(
                    "runtime",
                    "runtime_restart",
                    started=previous.started_monotonic,
                    owner=previous.reason,
                    operation_id=previous.restart_id,
                    code="runtime_restart_completed",
                )
            if runtime is not None:
                runtime.ready()
            if previous is not None and previous.restore_servers:
                context.start_server_restoration(
                    previous.restore_servers, restart_id=previous.restart_id
                )
            yield
        finally:
            if runtime is not None:
                cancelled = runtime.pop_cancelled_restart()
                if (
                    cancelled is not None
                    and context._diagnostics is not None
                    and context._diagnostics.accepting
                ):
                    cancelled_id, cancelled_by = cancelled
                    context._diagnostics.record(
                        "runtime",
                        "runtime_restart",
                        started=time.monotonic(),
                        error=asyncio.CancelledError(),
                        owner=cancelled_by,
                        operation_id=cancelled_id,
                        code="runtime_restart_cancelled",
                    )
            try:
                await context.shutdown()
            except BaseException:
                if runtime is not None:
                    runtime.finish(failed=True)
                raise
            else:
                if runtime is not None:
                    runtime.finish()

    return lifespan
