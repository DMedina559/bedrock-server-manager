"""Thread-safe web lifecycle control, independent of application services."""

import math
import os
import secrets
import time
from collections import deque
from dataclasses import dataclass
from threading import RLock
from typing import Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ...error import DependencyUnavailableError, OperationConflictError
from ...services.lifecycle import LifecyclePhase

RuntimeActionReason = Literal["administrator", "local_cli", "service", "signal"]
HostingMode = Literal["direct", "detached", "windows_service", "external_asgi"]

DEFAULT_MAX_RESTARTS = 5
DEFAULT_RESTART_WINDOW_SECONDS = 60.0


class RestartRateLimitError(OperationConflictError):
    """Raised when runtime restart requests exceed the configured sliding window."""

    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"Web runtime restart limit reached; retry after {self.retry_after_seconds}s"
        )


@dataclass(frozen=True)
class RestartMetadata:
    """Metadata carried from a restarting runtime generation into its successor."""

    restart_id: str
    reason: RuntimeActionReason
    started_monotonic: float
    restore_servers: tuple[str, ...] = ()


class RuntimeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: str
    pid: int
    phase: LifecyclePhase
    hosting_mode: HostingMode = "direct"
    debug: bool = False
    reload_enabled: bool = False
    restart_supported: bool = False
    shutdown_requested: bool
    shutdown_reason: RuntimeActionReason | None = None
    restart_requested: bool = False
    restart_reason: RuntimeActionReason | None = None


class ShutdownRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ShutdownResponse(RuntimeStatus):
    status: Literal["accepted"] = "accepted"


class RestartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RestartResponse(RuntimeStatus):
    status: Literal["accepted"] = "accepted"


class WebRunOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    debug: bool = False
    reload: bool = False
    reload_dirs: list[str] = Field(default_factory=list)
    reload_includes: list[str] = Field(default_factory=list)
    reload_excludes: list[str] = Field(default_factory=list)
    reload_delay: float = Field(default=0.25, gt=0)
    hosting_mode: HostingMode = "direct"
    instance_id: str | None = None


class WebHostController:
    """Coordinate consecutive runtime generations, external stops, and restart limits."""

    def __init__(
        self,
        *,
        hosting_mode: HostingMode = "direct",
        debug: bool = False,
        reload_enabled: bool = False,
        restart_supported: bool = True,
        max_restarts: int = DEFAULT_MAX_RESTARTS,
        restart_window_seconds: float = DEFAULT_RESTART_WINDOW_SECONDS,
        on_runtime_change: Callable[["WebRuntime"], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._lock = RLock()
        self.hosting_mode: HostingMode = hosting_mode
        self.debug = debug
        self.reload_enabled = reload_enabled
        self.restart_supported = restart_supported
        self.max_restarts = max_restarts
        self.restart_window_seconds = restart_window_seconds
        self._on_runtime_change = on_runtime_change
        self._clock = clock
        self._current: WebRuntime | None = None
        self._external_stop_reason: RuntimeActionReason | None = None
        self._restart_timestamps: deque[float] = deque()

    @property
    def current_runtime(self) -> "WebRuntime | None":
        with self._lock:
            return self._current

    @property
    def external_stop_requested(self) -> bool:
        with self._lock:
            return self._external_stop_reason is not None

    @property
    def external_stop_reason(self) -> RuntimeActionReason | None:
        with self._lock:
            return self._external_stop_reason

    def bind_runtime(self, runtime: "WebRuntime") -> None:
        """Register the active generation's runtime and apply any pending external stop."""
        callback: Callable[["WebRuntime"], None] | None = None
        with self._lock:
            self._current = runtime
            runtime._host = self
            runtime.configure(
                hosting_mode=self.hosting_mode,
                debug=self.debug,
                reload_enabled=self.reload_enabled,
                restart_supported=self.restart_supported,
            )
            if self._external_stop_reason is not None:
                runtime.cancel_restart(self._external_stop_reason)
            callback = self._on_runtime_change
        if callback is not None:
            callback(runtime)

    def reserve_restart_slot(self) -> None:
        """Record a restart attempt or raise when the sliding window is exhausted."""
        with self._lock:
            now = self._clock()
            cutoff = now - self.restart_window_seconds
            while self._restart_timestamps and self._restart_timestamps[0] <= cutoff:
                self._restart_timestamps.popleft()
            if len(self._restart_timestamps) >= self.max_restarts:
                oldest = self._restart_timestamps[0]
                retry_after = math.ceil(self.restart_window_seconds - (now - oldest))
                raise RestartRateLimitError(max(1, retry_after))
            self._restart_timestamps.append(now)

    def cancel_restart(self, reason: RuntimeActionReason) -> str | None:
        """Cancel any pending restart and prevent further generations from starting."""
        with self._lock:
            if self._external_stop_reason is None:
                self._external_stop_reason = reason
            current = self._current
        if current is not None:
            return current.cancel_restart(reason)
        return None

    def request_shutdown(self, reason: RuntimeActionReason) -> ShutdownResponse | None:
        """Cancel pending restarts and request graceful shutdown of the active runtime."""
        with self._lock:
            if self._external_stop_reason is None:
                self._external_stop_reason = reason
            current = self._current
        if current is None:
            return None
        if current.snapshot().phase in (LifecyclePhase.STOPPED, LifecyclePhase.FAILED):
            return None
        return current.request_shutdown(reason)


class WebRuntime:
    def __init__(
        self,
        instance_id: str | None = None,
        *,
        hosting_mode: HostingMode = "direct",
        debug: bool = False,
        reload_enabled: bool = False,
        restart_supported: bool = False,
        host: WebHostController | None = None,
        previous_restart: RestartMetadata | None = None,
    ):
        self.instance_id = instance_id or uuid4().hex
        self._token = secrets.token_urlsafe(32)
        self._readiness_token = secrets.token_urlsafe(32)
        self._restart_token = secrets.token_urlsafe(32)
        self._lock = RLock()
        self._exit: Callable[[], None] | None = None
        self._restart_callback: Callable[[], None] | None = None
        self.on_ready: Callable[[], None] | None = None
        self.hosting_mode: HostingMode = hosting_mode
        self.debug = debug
        self.reload_enabled = reload_enabled
        self.restart_supported = restart_supported
        self._host = host
        self.previous_restart = previous_restart
        self._phase = LifecyclePhase.STARTING
        self._shutdown_reason: RuntimeActionReason | None = None
        self._restart_reason: RuntimeActionReason | None = None
        self._restart_id: str | None = None
        self._restart_requested_monotonic: float | None = None
        self._cancelled_restart: tuple[str, RuntimeActionReason] | None = None

    def configure(
        self,
        *,
        hosting_mode: HostingMode | None = None,
        debug: bool | None = None,
        reload_enabled: bool | None = None,
        restart_supported: bool | None = None,
    ) -> None:
        """Update hosting capability metadata reported by :meth:`snapshot`."""
        with self._lock:
            if hosting_mode is not None:
                self.hosting_mode = hosting_mode
            if debug is not None:
                self.debug = debug
            if reload_enabled is not None:
                self.reload_enabled = reload_enabled
            if restart_supported is not None:
                self.restart_supported = restart_supported

    def attach(
        self,
        request_exit: Callable[[], None],
        *,
        request_restart: Callable[[], None] | None = None,
    ) -> None:
        with self._lock:
            if self._exit is not None or self._phase in (
                LifecyclePhase.STOPPED,
                LifecyclePhase.FAILED,
            ):
                raise OperationConflictError("Web runtime cannot attach another server")
            self._exit = request_exit
            if request_restart is not None:
                self._restart_callback = request_restart
                self.restart_supported = True
            if self._shutdown_reason is not None:
                request_exit()
            elif self._restart_reason is not None:
                (self._restart_callback or request_exit)()

    def ready(self) -> None:
        with self._lock:
            if (
                self._phase == LifecyclePhase.STARTING
                and self._shutdown_reason is None
                and self._restart_reason is None
            ):
                if self.on_ready is not None:
                    self.on_ready()
                self._phase = LifecyclePhase.READY

    def authenticate_local(self, token: str) -> bool:
        return secrets.compare_digest(
            token.encode("utf-8"), self._token.encode("ascii")
        )

    def authenticate_readiness(self, token: str) -> bool:
        """Validate the read-only capability issued for this runtime."""
        return secrets.compare_digest(
            token.encode("utf-8"), self._readiness_token.encode("ascii")
        )

    def authenticate_restart(self, token: str) -> bool:
        """Validate the local restart capability issued for this runtime."""
        return secrets.compare_digest(
            token.encode("utf-8"), self._restart_token.encode("ascii")
        )

    def snapshot(self) -> RuntimeStatus:
        with self._lock:
            return RuntimeStatus(
                instance_id=self.instance_id,
                pid=os.getpid(),
                phase=self._phase,
                hosting_mode=self.hosting_mode,
                debug=self.debug,
                reload_enabled=self.reload_enabled,
                restart_supported=self.restart_supported,
                shutdown_requested=self._shutdown_reason is not None,
                shutdown_reason=self._shutdown_reason,
                restart_requested=self._restart_reason is not None,
                restart_reason=self._restart_reason,
            )

    @property
    def should_restart(self) -> bool:
        """Whether this runtime exited specifically to transition into a successor generation."""
        with self._lock:
            return self._restart_reason is not None and self._shutdown_reason is None

    def pending_restart_metadata(
        self, *, restore_servers: tuple[str, ...] = ()
    ) -> RestartMetadata | None:
        """Return restart handoff metadata when a restart transition is active."""
        with self._lock:
            if (
                self._restart_reason is None
                or self._shutdown_reason is not None
                or self._restart_id is None
            ):
                return None
            return RestartMetadata(
                restart_id=self._restart_id,
                reason=self._restart_reason,
                started_monotonic=(
                    self._restart_requested_monotonic
                    if self._restart_requested_monotonic is not None
                    else time.monotonic()
                ),
                restore_servers=restore_servers,
            )

    def pop_cancelled_restart(self) -> tuple[str, RuntimeActionReason] | None:
        """Return and clear the cancelled restart ID and reason, if any."""
        with self._lock:
            cancelled = self._cancelled_restart
            self._cancelled_restart = None
            return cancelled

    def cancel_restart(self, reason: RuntimeActionReason) -> str | None:
        """Cancel a pending restart due to an external stop signal or service stop."""
        with self._lock:
            cancelled_id: str | None = None
            if self._restart_reason is not None:
                cancelled_id = self._restart_id
                if cancelled_id is not None:
                    self._cancelled_restart = (cancelled_id, reason)
                self._restart_reason = None
                self._restart_id = None
                self._restart_requested_monotonic = None
            if self._shutdown_reason is None:
                self._shutdown_reason = reason
                if self._phase not in (LifecyclePhase.STOPPED, LifecyclePhase.FAILED):
                    self._phase = LifecyclePhase.STOPPING
            return cancelled_id

    def accept_shutdown_with_cancellation(
        self, reason: RuntimeActionReason
    ) -> tuple[ShutdownResponse, str | None]:
        """Accept a shutdown request, cancelling any pending restart transition."""
        with self._lock:
            if self._exit is None and reason != "service":
                raise DependencyUnavailableError(
                    "Web server lifecycle control is unavailable"
                )
            if self._phase in (LifecyclePhase.STOPPED, LifecyclePhase.FAILED):
                raise OperationConflictError("Web runtime has already stopped")
            cancelled_restart_id: str | None = None
            if self._shutdown_reason is None:
                if self._restart_reason is not None:
                    cancelled_restart_id = self._restart_id
                    if cancelled_restart_id is not None:
                        self._cancelled_restart = (cancelled_restart_id, reason)
                    self._restart_reason = None
                    self._restart_id = None
                    self._restart_requested_monotonic = None
                self._shutdown_reason = reason
                self._phase = LifecyclePhase.STOPPING
            return (
                ShutdownResponse(**self.snapshot().model_dump()),
                cancelled_restart_id,
            )

    def accept_shutdown(self, reason: RuntimeActionReason) -> ShutdownResponse:
        receipt, _ = self.accept_shutdown_with_cancellation(reason)
        return receipt

    def accept_restart_with_status(
        self, reason: RuntimeActionReason
    ) -> tuple[RestartResponse, bool, str]:
        """Accept a restart request, returning ``(receipt, newly_accepted, restart_id)``."""
        with self._lock:
            if not self.restart_supported:
                raise DependencyUnavailableError(
                    "Web runtime restart is not supported in this hosting mode"
                )
            if (
                self._exit is None
                and self._restart_callback is None
                and reason != "service"
            ):
                raise DependencyUnavailableError(
                    "Web server lifecycle control is unavailable"
                )
            if self._phase in (LifecyclePhase.STOPPED, LifecyclePhase.FAILED):
                raise OperationConflictError("Web runtime has already stopped")
            if self._shutdown_reason is not None:
                raise OperationConflictError("Web runtime is already shutting down")
            if self._restart_reason is not None:
                assert self._restart_id is not None
                return (
                    RestartResponse(**self.snapshot().model_dump()),
                    False,
                    self._restart_id,
                )
            if self._host is not None:
                self._host.reserve_restart_slot()
            self._restart_reason = reason
            self._restart_id = uuid4().hex
            self._restart_requested_monotonic = time.monotonic()
            self._phase = LifecyclePhase.STOPPING
            return (
                RestartResponse(**self.snapshot().model_dump()),
                True,
                self._restart_id,
            )

    def accept_restart(self, reason: RuntimeActionReason) -> RestartResponse:
        receipt, _, _ = self.accept_restart_with_status(reason)
        return receipt

    def signal_exit(self) -> None:
        with self._lock:
            if self._exit is not None:
                self._exit()

    def signal_restart(self) -> None:
        with self._lock:
            callback = self._restart_callback or self._exit
            if callback is not None:
                callback()

    def request_shutdown(self, reason: RuntimeActionReason) -> ShutdownResponse:
        receipt = self.accept_shutdown(reason)
        self.signal_exit()
        return receipt

    def request_restart(self, reason: RuntimeActionReason) -> RestartResponse:
        receipt = self.accept_restart(reason)
        self.signal_restart()
        return receipt

    def finish(self, *, failed: bool = False) -> None:
        with self._lock:
            self._phase = LifecyclePhase.FAILED if failed else LifecyclePhase.STOPPED
            self._exit = None
            self._restart_callback = None
