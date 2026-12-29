"""Bounded lifecycle stages with explicit task ownership and diagnostics."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable, Iterable, Protocol

logger = logging.getLogger(__name__)
_pending: set[asyncio.Task] = set()


class LifecyclePhase(StrEnum):
    """Lifecycle phase for an application or managed subsystem."""

    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


class LifecycleDiagnosticsProtocol(Protocol):
    """Minimal diagnostics sink accepted by lifecycle stage runners."""

    stage: str | None
    stage_started_at: float | None
    stage_started_monotonic: float | None
    stage_timeout_seconds: float | None

    def record(
        self,
        category: str,
        name: str,
        *,
        started: float,
        error: BaseException | None = None,
    ) -> Any: ...


def is_application_ready(
    phase: str, *, state_loaded: bool, web_phase: str | None = None
) -> bool:
    """Require loaded state and ready application/web runtimes without starting services."""
    return (
        state_loaded
        and phase == LifecyclePhase.READY
        and (web_phase is None or web_phase == LifecyclePhase.READY)
    )


def _consume(task: asyncio.Task) -> None:
    _pending.discard(task)
    if not task.cancelled():
        task.exception()


async def run_stage(
    name: str,
    action: Callable[[], Any],
    timeout: float,
    grace: float,
    *,
    owned_tasks: set[asyncio.Task] | None = None,
    diagnostics: LifecycleDiagnosticsProtocol | None = None,
    component_tasks: set[asyncio.Task] | None = None,
) -> None:
    """Cancel overdue work without waiting indefinitely for cancellation handlers."""

    async def invoke() -> None:
        result = action()
        if inspect.isawaitable(result):
            await result

    started = time.monotonic()
    failure: BaseException | None = None
    if diagnostics is not None:
        diagnostics.stage = name
        diagnostics.stage_started_at = time.time()
        diagnostics.stage_started_monotonic = started
        diagnostics.stage_timeout_seconds = timeout
    task = asyncio.create_task(invoke(), name=f"lifecycle:{name}")
    _pending.add(task)
    task.add_done_callback(_consume)
    if owned_tasks is not None:
        owned_tasks.add(task)
        task.add_done_callback(owned_tasks.discard)
    if component_tasks is not None:
        component_tasks.add(task)
        task.add_done_callback(component_tasks.discard)
    logger.debug("Lifecycle stage '%s' started (deadline %.1fs).", name, timeout)
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout)
        if not done:
            raise TimeoutError(f"Lifecycle stage '{name}' exceeded {timeout:g}s")
        if task.cancelled():
            raise RuntimeError(f"Lifecycle stage '{name}' was cancelled")
        task.result()
    except BaseException as error:
        failure = error
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=grace)
            if not task.done():
                logger.error(
                    "Lifecycle stage '%s' did not stop within %.1fs of cancellation.",
                    name,
                    grace,
                )
        logger.error(
            "Lifecycle stage '%s' failed after %.2fs.",
            name,
            time.monotonic() - started,
            exc_info=True,
        )
        raise
    else:
        logger.debug(
            "Lifecycle stage '%s' completed in %.2fs.", name, time.monotonic() - started
        )
    finally:
        if diagnostics is not None:
            diagnostics.record("lifecycle", name, started=started, error=failure)
            if diagnostics.stage == name:
                diagnostics.stage = None
                diagnostics.stage_started_at = None
                diagnostics.stage_started_monotonic = None
                diagnostics.stage_timeout_seconds = None


@dataclass(frozen=True)
class LifecycleComponent:
    """Registered component managed by :class:`LifecycleManager`."""

    name: str
    start: Callable[[], Any] | None = None
    stop: Callable[[], Any] | None = None
    depends_on: tuple[str, ...] = ()
    start_timeout: float = 30.0
    stop_timeout: float = 15.0
    grace: float = 5.0


class LifecycleManager:
    """Dependency-ordered startup and reverse-ordered shutdown coordinator.

    Each manager owns its own task set and optional diagnostics sink without
    requiring global application state.
    """

    def __init__(
        self,
        *,
        diagnostics: LifecycleDiagnosticsProtocol | None = None,
    ) -> None:
        self.diagnostics = diagnostics
        self.owned_tasks: set[asyncio.Task] = set()
        self._component_tasks: dict[str, set[asyncio.Task]] = {}
        self._components: dict[str, LifecycleComponent] = {}
        self._started: list[str] = []
        self._phase: LifecyclePhase = LifecyclePhase.STOPPED
        self._transition_lock = asyncio.Lock()

    @property
    def phase(self) -> LifecyclePhase:
        """Current lifecycle phase."""
        return self._phase

    @property
    def started_components(self) -> tuple[str, ...]:
        """Names of components currently started, in startup order."""
        return tuple(self._started)

    def register(
        self,
        name: str,
        *,
        start: Callable[[], Any] | None = None,
        stop: Callable[[], Any] | None = None,
        depends_on: Iterable[str] = (),
        start_timeout: float = 30.0,
        stop_timeout: float = 15.0,
        grace: float = 5.0,
    ) -> None:
        """Register a named component and its optional start/stop hooks.

        :raises RuntimeError: When called while the manager is active.
        :raises ValueError: When ``name`` is empty or already registered.
        """
        if self._started or self._phase in {
            LifecyclePhase.STARTING,
            LifecyclePhase.READY,
            LifecyclePhase.STOPPING,
        }:
            raise RuntimeError(
                f"Cannot register component '{name}' while lifecycle is {self._phase.value}"
            )
        if not name or not name.strip():
            raise ValueError("Component name must be non-empty")
        if name in self._components:
            raise ValueError(f"Lifecycle component '{name}' is already registered")
        self._components[name] = LifecycleComponent(
            name=name,
            start=start,
            stop=stop,
            depends_on=tuple(depends_on),
            start_timeout=start_timeout,
            stop_timeout=stop_timeout,
            grace=grace,
        )

    def resolve_start_order(self) -> list[LifecycleComponent]:
        """Return components ordered so every dependency starts before its dependents.

        :raises ValueError: On unknown dependencies or dependency cycles.
        """
        visiting: set[str] = set()
        visited: set[str] = set()
        order: list[LifecycleComponent] = []

        def visit(name: str) -> None:
            if name in visited:
                return
            if name in visiting:
                raise ValueError(f"Lifecycle dependency cycle involving '{name}'")
            component = self._components.get(name)
            if component is None:
                raise ValueError(f"Unknown lifecycle dependency '{name}'")
            visiting.add(name)
            for dep in component.depends_on:
                visit(dep)
            visiting.remove(name)
            visited.add(name)
            order.append(component)

        for comp_name in self._components:
            visit(comp_name)
        return order

    async def start(self) -> None:
        """Start all registered components in dependency order.

        If any component fails, cleanup includes the partially started component.
        Dependencies of components that cannot stop remain owned for retry.

        :raises RuntimeError: When called while already starting, ready, or stopping.
        """
        async with self._transition_lock:
            if self._phase in {
                LifecyclePhase.STARTING,
                LifecyclePhase.READY,
                LifecyclePhase.STOPPING,
            }:
                raise RuntimeError(
                    f"Cannot start lifecycle manager from phase '{self._phase.value}'"
                )
            if self._started:
                raise RuntimeError(
                    "Cannot start lifecycle manager while previously started components remain active"
                )
            order = self.resolve_start_order()
            self._phase = LifecyclePhase.STARTING
            self._started = []
            try:
                for component in order:
                    self._started.append(component.name)
                    if component.start is not None:
                        await run_stage(
                            f"start:{component.name}",
                            component.start,
                            component.start_timeout,
                            component.grace,
                            owned_tasks=self.owned_tasks,
                            component_tasks=self._component_tasks.setdefault(
                                component.name, set()
                            ),
                            diagnostics=self.diagnostics,
                        )
            except BaseException:
                self._phase = LifecyclePhase.FAILED
                await self._stop_started(ignore_errors=True)
                raise
            self._phase = LifecyclePhase.READY

    async def stop(self) -> None:
        """Stop all started components in reverse startup order."""
        async with self._transition_lock:
            self._phase = LifecyclePhase.STOPPING
            first_error = await self._stop_started(ignore_errors=False)
            if first_error is not None:
                self._phase = LifecyclePhase.FAILED
                raise first_error
            self._phase = LifecyclePhase.STOPPED

    async def _stop_started(self, *, ignore_errors: bool) -> BaseException | None:
        first_error: BaseException | None = None
        retained: set[str] = set()

        def retain_with_dependencies(name: str) -> None:
            if name in retained:
                return
            retained.add(name)
            for dependency in self._components[name].depends_on:
                retain_with_dependencies(dependency)

        for name in reversed(self._started):
            if name in retained:
                continue
            component = self._components[name]
            if any(not task.done() for task in self._component_tasks.get(name, ())):
                retain_with_dependencies(name)
                if not ignore_errors and first_error is None:
                    first_error = RuntimeError(
                        f"Lifecycle component '{name}' still has an active stage"
                    )
                continue
            if component.stop is None:
                continue
            try:
                await run_stage(
                    f"stop:{component.name}",
                    component.stop,
                    component.stop_timeout,
                    component.grace,
                    owned_tasks=self.owned_tasks,
                    component_tasks=self._component_tasks.setdefault(name, set()),
                    diagnostics=self.diagnostics,
                )
            except BaseException as error:
                retain_with_dependencies(name)
                if not ignore_errors and first_error is None:
                    first_error = error
        self._started = [name for name in self._started if name in retained]
        return first_error
