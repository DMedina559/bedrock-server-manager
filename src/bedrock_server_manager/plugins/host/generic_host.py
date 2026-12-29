"""Generic, host-agnostic plugin discovery, dependency ordering, and lifecycle host."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import sys
import threading
import types
import weakref
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar
from uuid import uuid4

from ..sdk.generic import GenericPluginBase

HostAPI = TypeVar("HostAPI")
PluginLifecycleState = Literal["loading", "loaded", "unloading", "pending_cleanup"]
logger = logging.getLogger(__name__)

_NAMESPACE_LOCK = threading.Lock()
_CLAIMED_NAMESPACES: set[str] = set()


def _release_namespace(namespace: str) -> None:
    with _NAMESPACE_LOCK:
        _CLAIMED_NAMESPACES.discard(namespace)


class GenericPluginLoader:
    """Shared plugin discovery, namespace ownership, dynamic import, and bytecode cleanup."""

    def __init__(
        self,
        *,
        module_namespace: str | None = None,
        exclusive_namespace: bool = True,
    ) -> None:
        self._exclusive_namespace = exclusive_namespace
        if exclusive_namespace:
            self._module_namespace = self._claim_namespace(module_namespace)
            self._finalizer: weakref.finalize | None = weakref.finalize(
                self, _release_namespace, self._module_namespace
            )
        else:
            normalized = (module_namespace or "bsm_plugins").strip()
            if not normalized or not normalized.isidentifier():
                raise ValueError(
                    f"Plugin module_namespace must be a valid Python identifier: {module_namespace!r}"
                )
            self._module_namespace = normalized
            self._finalizer = None
        self._plugin_paths: dict[str, Path] = {}
        self._imported_plugins: set[str] = set()
        self._closed = False

    @staticmethod
    def _claim_namespace(requested: str | None) -> str:
        with _NAMESPACE_LOCK:
            if requested is None:
                while True:
                    candidate = f"bsm_vendored_plugins_{uuid4().hex[:12]}"
                    if (
                        candidate not in _CLAIMED_NAMESPACES
                        and candidate not in sys.modules
                    ):
                        _CLAIMED_NAMESPACES.add(candidate)
                        return candidate
            normalized = requested.strip()
            if not normalized or not normalized.isidentifier():
                raise ValueError(
                    f"Plugin module_namespace must be a valid Python identifier: {requested!r}"
                )
            if normalized in _CLAIMED_NAMESPACES or normalized in sys.modules:
                raise ValueError(
                    f"Plugin module_namespace '{normalized}' is already in use"
                )
            _CLAIMED_NAMESPACES.add(normalized)
            return normalized

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"{type(self).__name__} is closed")

    def close(self) -> None:
        """Purge exclusively owned modules and release the claimed namespace (idempotent)."""
        if self._closed:
            return
        if self._exclusive_namespace:
            self.purge_all_modules(preserve_root=False)
        self._closed = True
        if self._finalizer is not None and self._finalizer.alive:
            self._finalizer()

    @property
    def closed(self) -> bool:
        """Whether this loader has been closed and released its namespace."""
        return self._closed

    @property
    def module_namespace(self) -> str:
        """``sys.modules`` namespace used by this loader."""
        return self._module_namespace

    @staticmethod
    def _invalidate_source_bytecode(entry_path: Path) -> None:
        """Remove cached ``.pyc`` bytecode for a standalone file or package tree."""
        targets: list[Path] = []
        if entry_path.name == "__init__.py":
            pkg_dir = entry_path.parent
            if pkg_dir.is_dir():
                targets.extend(pkg_dir.rglob("*.py"))
        elif entry_path.is_file():
            targets.append(entry_path)

        for py_file in targets:
            try:
                pyc = Path(importlib.util.cache_from_source(str(py_file)))
                if pyc.is_file():
                    pyc.unlink(missing_ok=True)
            except Exception:
                logger.debug("Could not remove bytecode cache for %s", py_file)

    def purge_plugin_modules(self, name: str) -> None:
        """Remove a plugin's imported modules, submodules, and ``.pyc`` caches."""
        self._ensure_open()
        prefix = f"{self._module_namespace}.{name}"
        dot_prefix = f"{prefix}."
        for key in list(sys.modules):
            if key == prefix or key.startswith(dot_prefix):
                sys.modules.pop(key, None)
        entry_path = self._plugin_paths.pop(name, None)
        if entry_path is not None:
            self._invalidate_source_bytecode(entry_path)
        self._imported_plugins.discard(name)

    def purge_all_modules(self, *, preserve_root: bool = False) -> None:
        """Remove all imported plugin modules and caches under this loader's namespace."""
        self._ensure_open()
        for name in list(self._imported_plugins):
            self.purge_plugin_modules(name)
        prefix = f"{self._module_namespace}."
        for key in list(sys.modules):
            if (not preserve_root and key == self._module_namespace) or key.startswith(
                prefix
            ):
                sys.modules.pop(key, None)
        importlib.invalidate_caches()

    def _purge_plugin_modules(self, name: str) -> None:
        self.purge_plugin_modules(name)

    def _purge_all_imported_modules(self, *, preserve_root: bool = False) -> None:
        self.purge_all_modules(preserve_root=preserve_root)

    def discover(self, directories: Iterable[Path]) -> dict[str, Path]:
        """Discover standalone ``.py`` and package plugins across ``directories``."""
        found: dict[str, Path] = {}
        for directory in directories:
            root = Path(directory)
            if not root.is_dir():
                continue
            for entry in sorted(root.iterdir()):
                if entry.name.startswith((".", "_")):
                    continue
                if entry.is_file() and entry.suffix == ".py":
                    found[entry.stem] = entry
                elif entry.is_dir() and (entry / "__init__.py").is_file():
                    found[entry.name] = entry / "__init__.py"
        return found

    def load_plugin_class(
        self,
        name: str,
        entry_path: Path,
        *,
        base_class: type[GenericPluginBase[Any]] = GenericPluginBase,
        cancellation_event: threading.Event | None = None,
        require_defined_in_module: bool = True,
    ) -> type[GenericPluginBase[Any]]:
        """Import ``entry_path`` and return its concrete ``base_class`` subclass."""
        self._ensure_open()
        if cancellation_event is not None and cancellation_event.is_set():
            raise InterruptedError("Plugin import cancelled")
        if self._module_namespace not in sys.modules:
            ns_pkg = types.ModuleType(self._module_namespace)
            ns_pkg.__path__ = []
            sys.modules[self._module_namespace] = ns_pkg
        module_name = f"{self._module_namespace}.{name}"
        is_package = entry_path.name == "__init__.py"
        spec = importlib.util.spec_from_file_location(
            module_name,
            str(entry_path),
            submodule_search_locations=[str(entry_path.parent)] if is_package else None,
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not create module spec for plugin '{name}'")
        module = importlib.util.module_from_spec(spec)
        if cancellation_event is not None and cancellation_event.is_set():
            raise InterruptedError("Plugin import cancelled")
        sys.modules[module_name] = module
        self._imported_plugins.add(name)
        self._plugin_paths[name] = entry_path
        try:
            spec.loader.exec_module(module)
            if cancellation_event is not None and cancellation_event.is_set():
                raise InterruptedError("Plugin import cancelled")
        except BaseException:
            self._purge_plugin_modules(name)
            raise

        for obj in vars(module).values():
            if (
                inspect.isclass(obj)
                and issubclass(obj, base_class)
                and obj is not base_class
                and (not require_defined_in_module or obj.__module__ == module_name)
            ):
                return obj
        self._purge_plugin_modules(name)
        raise ValueError(
            f"Plugin module '{name}' does not define a {base_class.__name__} subclass"
        )

    def resolve_load_order(
        self, classes: Mapping[str, type[GenericPluginBase[Any]]]
    ) -> list[str]:
        """Topologically order plugins by ``dependencies`` and ``optional_dependencies``.

        :raises ValueError: On missing required dependencies or dependency cycles.
        """
        visiting: set[str] = set()
        visited: set[str] = set()
        order: list[str] = []

        def visit(name: str) -> None:
            if name in visited:
                return
            if name in visiting:
                raise ValueError(f"Plugin dependency cycle involving '{name}'")
            cls = classes.get(name)
            if cls is None:
                raise ValueError(f"Missing required plugin dependency '{name}'")
            visiting.add(name)
            for dep in getattr(cls, "dependencies", ()):
                visit(dep)
            for opt in getattr(cls, "optional_dependencies", ()):
                if opt in classes:
                    visit(opt)
            visiting.remove(name)
            visited.add(name)
            order.append(name)

        for plugin_name in classes:
            visit(plugin_name)
        return order


class GenericPluginHost(GenericPluginLoader, Generic[HostAPI]):
    """Discover, dependency-order, load, and unload :class:`GenericPluginBase` plugins.

    Each host instance claims an exclusive ``sys.modules`` namespace, serializes
    load/unload transitions, preserves plugin ownership across interrupted or
    failed unloads for safe retry, invalidates plugin-scoped bytecode caches on
    unload, and rolls back partially activated plugins on startup failure.
    Synchronous hooks run in worker threads; use async hooks for event-loop work.
    """

    def __init__(
        self,
        *,
        api_factory: Callable[[str], HostAPI],
        logger_factory: Callable[[str], logging.Logger] | None = None,
        module_namespace: str | None = None,
        hook_timeout: float | None = 30.0,
        exclusive_namespace: bool = True,
    ) -> None:
        super().__init__(
            module_namespace=module_namespace,
            exclusive_namespace=exclusive_namespace,
        )
        self._api_factory = api_factory
        self._logger_factory = logger_factory or (
            lambda name: logging.getLogger(f"plugin.{name}")
        )
        self._hook_timeout = hook_timeout
        self._hook_tasks: dict[str, asyncio.Task[None]] = {}
        self.plugins: dict[str, GenericPluginBase[HostAPI]] = {}
        self._load_order: list[str] = []
        self._states: dict[str, PluginLifecycleState] = {}
        self._lock = asyncio.Lock()

    def close(self) -> None:
        """Release the claimed module namespace once no plugins remain active.

        Closing is idempotent. Once closed, loading or unloading plugins on this
        host instance raises :class:`RuntimeError`.

        :raises RuntimeError: When plugins are still loaded or pending cleanup.
        """
        if self._closed:
            return
        if self.plugins or self._load_order or self.pending_cleanup:
            raise RuntimeError(
                "Cannot close GenericPluginHost while plugins are still loaded or pending cleanup"
            )
        super().close()

    @property
    def load_order(self) -> tuple[str, ...]:
        """Plugin names currently tracked, in dependency order."""
        return tuple(self._load_order)

    @property
    def plugin_states(self) -> dict[str, PluginLifecycleState]:
        """Copy of current lifecycle states for all tracked plugins."""
        return dict(self._states)

    @property
    def pending_cleanup(self) -> tuple[str, ...]:
        """Names of plugins whose unload was interrupted or failed and need retry."""
        return tuple(
            name for name, state in self._states.items() if state == "pending_cleanup"
        )

    def _check_pending_hook(self, name: str) -> None:
        pending = self._hook_tasks.get(name)
        if pending is not None:
            if not pending.done():
                raise RuntimeError(
                    f"Plugin '{name}' still has an active lifecycle hook"
                )
            self._hook_tasks.pop(name, None)

    async def _invoke_hook(self, name: str, hook: Callable[[], object]) -> None:
        self._check_pending_hook(name)
        is_async = inspect.iscoroutinefunction(hook)

        async def invoke() -> None:
            result = hook() if is_async else await asyncio.to_thread(hook)
            if inspect.isawaitable(result):
                await result

        task = asyncio.create_task(invoke(), name=f"plugin-hook:{name}")
        self._hook_tasks[name] = task

        def consume(done: asyncio.Task[None]) -> None:
            if not done.cancelled():
                done.exception()

        task.add_done_callback(consume)
        try:
            done, _ = await asyncio.wait({task}, timeout=self._hook_timeout)
            if not done:
                raise TimeoutError(f"Plugin '{name}' lifecycle hook timed out")
            task.result()
        except BaseException:
            # A synchronous hook cannot be forcibly stopped. Retain ownership
            # until its thread returns; asynchronous hooks can be cancelled.
            if is_async and not task.done():
                task.cancel()
                grace = (
                    min(self._hook_timeout, 2.0)
                    if self._hook_timeout is not None
                    else 2.0
                )
                try:
                    await asyncio.wait({task}, timeout=grace)
                except BaseException:
                    pass
            raise
        finally:
            if task.done():
                self._hook_tasks.pop(name, None)

    async def load_all(self, directories: Iterable[Path]) -> list[str]:
        """Discover, order, instantiate, and load all plugins in ``directories``.

        :raises RuntimeError: When the host is closed or plugins are already loaded or pending cleanup.
        """
        async with self._lock:
            self._ensure_open()
            if self.plugins or self._load_order or self.pending_cleanup:
                raise RuntimeError(
                    "Plugins are already loaded or pending cleanup; call unload_all() first"
                )
            loaded: list[str] = []
            try:
                discovered = self.discover(directories)
                classes = {
                    name: self.load_plugin_class(name, path)
                    for name, path in discovered.items()
                }
                order = self.resolve_load_order(classes)
                for name in order:
                    cls = classes[name]
                    instance = cls(
                        name, self._api_factory(name), self._logger_factory(name)
                    )
                    # Register ownership before on_load() so partial activation rolls back.
                    self.plugins[name] = instance
                    self._load_order.append(name)
                    self._states[name] = "loading"
                    on_load = getattr(instance, "on_load", None)
                    if callable(on_load):
                        await self._invoke_hook(name, on_load)
                    self._states[name] = "loaded"
                    loaded.append(name)
            except BaseException:
                await self._unload_unlocked(raise_on_error=False)
                raise
            return loaded

    async def unload_all(self) -> None:
        """Unload all loaded or pending-cleanup plugins in reverse load order.

        Ownership is retained for any plugin whose ``on_unload()`` is cancelled
        or fails, and reverse-order teardown stops so its dependencies stay
        available until a subsequent ``unload_all()`` retries cleanup.
        """
        async with self._lock:
            self._ensure_open()
            await self._unload_unlocked(raise_on_error=True)

    async def _unload_unlocked(self, *, raise_on_error: bool) -> None:
        first_error: Exception | None = None
        for name in list(reversed(self._load_order)):
            instance = self.plugins.get(name)
            self._states[name] = "unloading"
            try:
                self._check_pending_hook(name)
                if instance is not None:
                    on_unload = getattr(instance, "on_unload", None)
                    if callable(on_unload):
                        await self._invoke_hook(name, on_unload)
            except asyncio.CancelledError:
                self._states[name] = "pending_cleanup"
                raise
            except Exception as error:
                self._states[name] = "pending_cleanup"
                logger.warning("Plugin '%s' on_unload failed", name, exc_info=True)
                if raise_on_error and first_error is None:
                    first_error = error
                # Stop teardown so dependencies remain loaded for retry.
                break
            # Cleanup succeeded: release ownership and purge modules + bytecode.
            self.plugins.pop(name, None)
            if name in self._load_order:
                self._load_order.remove(name)
            self._states.pop(name, None)
            self._purge_plugin_modules(name)

        if not self._load_order and not self.plugins:
            self._purge_all_imported_modules()
        else:
            importlib.invalidate_caches()

        if first_error is not None:
            raise first_error
