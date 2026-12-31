"""One lifecycle-owned sampler shared by HTTP and WebSocket consumers."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from typing import TYPE_CHECKING, Any, Callable

import psutil

from ..diagnostics.models import MetricsDiagnostics
from ..foundation.concurrency import run_in_thread
from ..foundation.revision import revision_clock
from ..logging import RepeatedFailureReporter
from ..models.system import MetricsSample, MetricsSnapshot, ServerMetrics

if TYPE_CHECKING:
    from ..bedrock.server_instance import BedrockServer
    from ..context import AppContext
    from ..web.realtime.websocket_manager import ConnectionManager

logger = logging.getLogger(__name__)
_UNSET = object()


def _normalize_process_info(info: dict[str, Any] | None) -> dict[str, Any] | None:
    """Round noisy process telemetry floats to avoid sub-decimal churn."""
    if not isinstance(info, dict):
        return info
    normalized = dict(info)
    for key in ("cpu_percent", "memory_mb"):
        value = normalized.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            normalized[key] = round(float(value), 1)
    return normalized


class MetricsService:
    history_limit = 180

    def __init__(self, app_context: "AppContext") -> None:
        self.context = app_context
        self._history: deque[MetricsSample] = deque(maxlen=self.history_limit)
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._snapshot_lock = asyncio.Lock()
        self._process: Any = None
        self._net: Any = None
        self._disk: Any = None
        self._cpu: Any = None
        self._time: float | None = None
        self._failures = RepeatedFailureReporter(logger)
        self.telemetry = MetricsDiagnostics()
        self._lag_observations: deque[tuple[float, float]] = deque(maxlen=180)
        self._last_success_monotonic: float | None = None
        self._last_broadcast_signature: str | None = None
        self._delivered_metric_clients: set[str] = set()

    @property
    def interval_seconds(self) -> float:
        return float(
            self.context.settings.get("monitoring.app_metrics_interval_sec", 3)
        )

    def _collect(self) -> dict[str, Any]:
        """OS reads run outside the event loop; retain CPU and rate baselines."""
        now = time.monotonic()
        elapsed = now - self._time if self._time is not None else None
        values: dict[str, Any] = {}
        try:
            if self._process is None:
                self._process = psutil.Process(os.getpid())
                self._process.cpu_percent(None)
            else:
                values["app_cpu_percent"] = round(
                    max(0.0, self._process.cpu_percent(None)), 1
                )
            with self._process.oneshot():
                values.update(
                    app_ram_mb=round(self._process.memory_info().rss / 1024**2, 1),
                    thread_count=self._process.num_threads(),
                    uptime_seconds=round(
                        max(0.0, time.time() - self._process.create_time()), 1
                    ),
                )
        except (psutil.Error, OSError):
            self._process = None
        try:
            memory = psutil.virtual_memory()
            values.update(
                sys_ram_mb=round(memory.used / 1024**2, 1),
                sys_ram_total_mb=round(memory.total / 1024**2, 1),
                sys_ram_percent=round(memory.percent, 1),
            )
            cpu = psutil.cpu_times()
            if self._cpu is not None:
                total = (
                    sum(cpu) - getattr(cpu, "guest", 0) - getattr(cpu, "guest_nice", 0)
                ) - (
                    sum(self._cpu)
                    - getattr(self._cpu, "guest", 0)
                    - getattr(self._cpu, "guest_nice", 0)
                )
                idle = (cpu.idle + getattr(cpu, "iowait", 0)) - (
                    self._cpu.idle + getattr(self._cpu, "iowait", 0)
                )
                if total > 0:
                    values["sys_cpu_percent"] = round(
                        max(0.0, min(100.0, 100 * (total - idle) / total)), 1
                    )
            self._cpu = cpu
        except (psutil.Error, OSError):
            self._cpu = None
        for attribute, read, fields in (
            (
                "_net",
                psutil.net_io_counters,
                (("net_tx_kib_s", "bytes_sent"), ("net_rx_kib_s", "bytes_recv")),
            ),
            (
                "_disk",
                psutil.disk_io_counters,
                (
                    ("disk_read_kib_s", "read_bytes"),
                    ("disk_write_kib_s", "write_bytes"),
                ),
            ),
        ):
            try:
                counters = read()
                previous = getattr(self, attribute)
                if (
                    counters is not None
                    and previous is not None
                    and elapsed is not None
                    and elapsed > 0
                ):
                    for field, counter in fields:
                        delta = getattr(counters, counter) - getattr(previous, counter)
                        if delta >= 0:
                            values[field] = round(delta / 1024 / elapsed, 1)
                setattr(self, attribute, counters)
            except (psutil.Error, OSError):
                setattr(self, attribute, None)
        try:
            import shutil
            from pathlib import Path

            from ..filesystem.storage import existing_anchor

            raw_target = (
                self.context.settings.get("paths.servers")
                or self.context.settings.config_dir
                or "."
            )
            anchor = existing_anchor(Path(str(raw_target)))
            if anchor is not None:
                usage = shutil.disk_usage(anchor)
                total = max(0, int(usage.total))
                free = max(0, int(usage.free))
                used = max(0, int(usage.used))
                values["disk_free_bytes"] = free
                values["disk_total_bytes"] = total
                values["disk_used_percent"] = (
                    round(min(100.0, max(0.0, (used / total) * 100.0)), 1)
                    if total > 0
                    else 0.0
                )
        except OSError:
            pass
        self._time = now
        return values

    async def sample(self, lag_ms: float = 0.0) -> MetricsSample:
        async with self._lock:
            started = time.monotonic()
            stats = self.telemetry
            stats.attempts += 1
            lag_ms = max(0.0, lag_ms)
            self._lag_observations.append((started, lag_ms))
            while (
                self._lag_observations and self._lag_observations[0][0] < started - 60
            ):
                self._lag_observations.popleft()
            stats.event_loop_lag_ms = lag_ms
            stats.recent_max_event_loop_lag_ms = max(
                value for _, value in self._lag_observations
            )
            if lag_ms >= stats.event_loop_lag_threshold_ms:
                stats.event_loop_lag_breaches += 1
            try:
                sample = await self._sample(lag_ms)
                stats.successes += 1
                stats.last_error_type = None
                stats.last_sample_at = sample.timestamp
                stats.interval_seconds = self.interval_seconds
                stats.warming_up = stats.successes < 2
                stats.unavailable_measurements = [
                    name
                    for name in (
                        "app_cpu_percent",
                        "app_ram_mb",
                        "thread_count",
                        "uptime_seconds",
                        "sys_cpu_percent",
                        "sys_ram_mb",
                        "sys_ram_total_mb",
                        "sys_ram_percent",
                        "net_tx_kib_s",
                        "net_rx_kib_s",
                        "disk_read_kib_s",
                        "disk_write_kib_s",
                    )
                    if getattr(sample, name) is None
                ]
                if self._last_success_monotonic is not None:
                    stats.missed_intervals += max(
                        0,
                        int(
                            (started - self._last_success_monotonic)
                            / self.interval_seconds
                        )
                        - 1,
                    )
                self._last_success_monotonic = started
                return sample
            except Exception as error:
                stats.failures += 1
                stats.last_error_type = type(error).__name__
                if self.context._diagnostics is not None:
                    self.context._diagnostics.record(
                        "metrics", "sample", started=started, error=error
                    )
                raise
            finally:
                stats.last_duration_ms = max(0, (time.monotonic() - started) * 1000)

    def diagnostic_snapshot(self) -> MetricsDiagnostics:
        """Expose sampler metadata without triggering resource reads."""
        result = self.telemetry.model_copy(deep=True)
        if result.last_sample_at is not None:
            result.sample_age_seconds = max(0, time.time() - result.last_sample_at)
        result.interval_seconds = self.interval_seconds
        return result

    async def _sample(self, lag_ms: float = 0.0) -> MetricsSample:
        stamp = revision_clock.capture()
        task_count = len(asyncio.all_tasks())
        values = await run_in_thread(self._collect)

        semaphore = asyncio.Semaphore(16)

        async def _sample_server(name: str) -> ServerMetrics:
            async with semaphore:
                try:
                    info = _normalize_process_info(
                        await self.context.get_server(name).get_process_info()
                    )
                    return ServerMetrics.model_validate(
                        {
                            "server_name": name,
                            **{
                                key: value
                                for key, value in (info or {}).items()
                                if key in {"pid", "cpu_percent", "memory_mb"}
                            },
                        }
                    )
                except Exception:
                    logger.debug(
                        "Process metrics unavailable for server '%s'.",
                        name,
                        exc_info=True,
                    )
                    return ServerMetrics(server_name=name)

        running_names = [
            name
            for name in self.context.state.servers.servers
            # Lifecycle/startup monitoring owns process discovery. Sampling
            # must not repeatedly probe PID files for known stopped servers.
            if self.context.state.runtime.get_server_runtime(name).running
        ]
        servers = list(
            await asyncio.gather(*(_sample_server(name) for name in running_names))
        )
        sample = MetricsSample(
            timestamp=time.time(),
            asyncio_task_count=task_count,
            background_task_count=self.context.task_manager.active_task_count,
            loop_lag_ms=round(max(0.0, lag_ms), 1),
            servers=servers,
            **values,
            **stamp,
        )
        self._history.append(sample)
        return sample.model_copy(deep=True)

    async def snapshot(self) -> MetricsSnapshot:
        async with self._snapshot_lock:
            if not self._history and self._lock.locked():
                async with self._lock:
                    pass
            if not self._history:
                await self.sample()
        latest = self._history[-1]
        return MetricsSnapshot(
            latest=latest.model_copy(deep=True),
            history=[sample.model_copy(deep=True) for sample in self._history],
            interval_seconds=self.interval_seconds,
            history_limit=self.history_limit,
            epoch=latest.epoch,
            revision=latest.revision,
        )

    @staticmethod
    def _broadcast_signature(sample: MetricsSample) -> str:
        """Build a stable signature ignoring per-tick timestamps and uptime drift."""
        payload = sample.model_dump(
            mode="json",
            exclude={"timestamp", "epoch", "revision", "uptime_seconds", "loop_lag_ms"},
        )
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    async def _run(self) -> None:
        deadline = asyncio.get_running_loop().time()
        while True:
            try:
                sample = await self.sample(
                    (asyncio.get_running_loop().time() - deadline) * 1000
                )
                manager = self.context.connection_manager
                direct_clients = set(
                    manager.subscriptions.get("application-metrics", ())
                )
                if direct_clients:
                    signature = self._broadcast_signature(sample)
                    message = {
                        "type": "resource_update",
                        "topic": "application-metrics",
                        "data": sample.model_dump(mode="json"),
                    }
                    if signature != self._last_broadcast_signature:
                        await manager.broadcast_to_topic(
                            "application-metrics", message, include_wildcard=False
                        )
                        self._last_broadcast_signature = signature
                        self._delivered_metric_clients = set(direct_clients)
                    else:
                        new_clients = direct_clients - self._delivered_metric_clients
                        if new_clients:
                            await asyncio.gather(
                                *(
                                    manager.send_to_client(message, client_id)
                                    for client_id in new_clients
                                ),
                                return_exceptions=True,
                            )
                        self._delivered_metric_clients = set(direct_clients)
                else:
                    self._last_broadcast_signature = None
                    self._delivered_metric_clients.clear()
                self._failures.recover("application metrics")
            except Exception as error:
                self._failures.report(
                    "application metrics",
                    "Application metrics unavailable (%s): %s; retrying.",
                    error,
                )
            try:
                interval = self.interval_seconds
            except Exception:
                interval = 5.0
            deadline = asyncio.get_running_loop().time() + interval
            await asyncio.sleep(interval)

    def check_health(self) -> bool:
        """Require a live sampler and a recent successful observation."""
        return bool(
            self._task is not None
            and not self._task.done()
            and self._history
            and time.time() - self._history[-1].timestamp <= self.interval_seconds * 3
        )

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="application-metrics")

    async def shutdown(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class ResourceMonitor:
    """
    A background task that periodically gathers and broadcasts resource usage
    for servers that have active WebSocket subscribers.
    """

    def __init__(
        self,
        connection_manager: ConnectionManager,
        server_provider: Callable[[str], "BedrockServer"] | None = None,
        interval_provider: Callable[[], float] | None = None,
    ):
        """Initialize the ResourceMonitor with explicit dependencies.

        :param connection_manager: The WebSocket connection manager.
        :param server_provider: Optional callable returning a BedrockServer instance by name.
        """
        self.connection_manager = connection_manager
        self.server_provider = server_provider
        self.interval_provider = interval_provider or (lambda: 3.0)
        self._task: asyncio.Task | None = None
        self._failures = RepeatedFailureReporter(logger)
        self._last_process_info: dict[str, Any] = {}
        self._delivered_clients: dict[str, set[str]] = {}

    async def _monitor_loop(self):
        """
        The main loop that continuously checks for subscriptions and broadcasts data.
        """
        while True:
            try:
                connection_manager = self.connection_manager
                # Get a copy of topics to avoid issues with concurrent modifications
                topics = list(connection_manager.subscriptions.keys())
                active_resource_topics = {
                    topic
                    for topic in topics
                    if topic.startswith("resource-monitor:")
                    and connection_manager.subscriptions.get(topic)
                }
                for stale_topic in (
                    set(self._last_process_info) - active_resource_topics
                ):
                    self._last_process_info.pop(stale_topic, None)
                    self._delivered_clients.pop(stale_topic, None)

                semaphore = asyncio.Semaphore(16)

                async def _broadcast_topic(topic: str) -> None:
                    if not topic.startswith("resource-monitor:"):
                        return
                    # Check if anyone is actually subscribed to this topic
                    direct_clients = set(
                        connection_manager.subscriptions.get(topic, ())
                    )
                    if not direct_clients:
                        return

                    server_name = topic.split(":", 1)[1]
                    if server_name and callable(self.server_provider):
                        try:
                            async with semaphore:
                                server = self.server_provider(server_name)
                                if server:
                                    process_info = _normalize_process_info(
                                        await server.get_process_info()
                                    )
                                    previous = self._last_process_info.get(
                                        topic, _UNSET
                                    )
                                    delivered = self._delivered_clients.get(
                                        topic, set()
                                    )
                                    new_clients = direct_clients - delivered
                                    if process_info != previous:
                                        revision = revision_clock.capture()
                                        message = {
                                            "type": "resource_update",
                                            "topic": topic,
                                            "data": {
                                                "status": "success",
                                                "process_info": process_info,
                                                **revision,
                                            },
                                        }
                                        await connection_manager.broadcast_to_topic(
                                            topic, message, include_wildcard=False
                                        )
                                        self._last_process_info[topic] = process_info
                                        self._delivered_clients[topic] = set(
                                            direct_clients
                                        )
                                    elif new_clients:
                                        revision = revision_clock.capture()
                                        message = {
                                            "type": "resource_update",
                                            "topic": topic,
                                            "data": {
                                                "status": "success",
                                                "process_info": process_info,
                                                **revision,
                                            },
                                        }
                                        await asyncio.gather(
                                            *(
                                                connection_manager.send_to_client(
                                                    message, client_id
                                                )
                                                for client_id in new_clients
                                            ),
                                            return_exceptions=True,
                                        )
                                        self._delivered_clients[topic] = set(
                                            direct_clients
                                        )
                                    else:
                                        self._delivered_clients[topic] = (
                                            delivered & direct_clients
                                        )
                        except Exception as topic_error:
                            self._failures.report(
                                f"resource-monitor:{server_name}",
                                "Resource update for %s failed: %s",
                                topic_error,
                            )

                await asyncio.gather(*(_broadcast_topic(topic) for topic in topics))
                self._failures.recover("resource monitoring")
            except Exception as e:
                self._failures.report(
                    "resource monitoring",
                    "Resource updates unavailable (%s): %s; retrying.",
                    e,
                )

            try:
                interval = self.interval_provider()
            except Exception:
                interval = 5.0
            await asyncio.sleep(interval)

    def start(self):
        """Start the background monitoring task."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._monitor_loop())
            logger.debug("Resource monitor background task started.")

    def stop(self):
        """Stop the background monitoring task."""
        if self._task and not self._task.done():
            self._task.cancel()
            self._task = None
            logger.debug("Resource monitor background task stopped.")

    async def shutdown(self) -> None:
        """Cancel and await the monitor before releasing its dependencies."""
        task = self._task
        self.stop()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
