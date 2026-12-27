"""Generic, host-agnostic plugin discovery, dependency ordering, and lifecycle host."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import sys
import types
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Generic, TypeVar
from uuid import uuid4

from ..sdk.generic import GenericPluginBase

HostAPI = TypeVar("HostAPI")
logger = logging.getLogger(__name__)


class GenericPluginHost(Generic[HostAPI]):
    """Discover, dependency-order, load, and unload :class:`GenericPluginBase` plugins.

    Each host instance owns an isolated ``sys.modules`` namespace, serializes
    load/unload transitions, rolls back partially activated plugins and imported
    modules on failure, and purges package submodules on unload.
    """

    def __init__(
        self,
        *,
        api_factory: Callable[[str], HostAPI],
        logger_factory: Callable[[str], logging.Logger] | None = None,
        module_namespace: str | None = None,
    ) -> None:
        self._api_factory = api_factory
        self._logger_factory = logger_factory or (
            lambda name: logging.getLogger(f"plugin.{name}")
        )
        self._module_namespace = (
            module_namespace
            if module_namespace is not None
            else f"bsm_vendored_plugins_{uuid4().hex[:12]}"
        )
        self.plugins: dict[str, GenericPluginBase[HostAPI]] = {}
        self._load_order: list[str] = []
        self._imported_plugins: set[str] = set()
        self._lock = asyncio.Lock()

    @property
    def module_namespace(self) -> str:
        """Isolated ``sys.modules`` namespace owned by this host instance."""
        return self._module_namespace

    @property
    def load_order(self) -> tuple[str, ...]:
        """Plugin names currently loaded, in dependency order."""
        return tuple(self._load_order)

    def _purge_plugin_modules(self, name: str) -> None:
        prefix = f"{self._module_namespace}.{name}"
        dot_prefix = f"{prefix}."
        for key in list(sys.modules):
            if key == prefix or key.startswith(dot_prefix):
                sys.modules.pop(key, None)
        self._imported_plugins.discard(name)

    def _purge_all_imported_modules(self) -> None:
        for name in list(self._imported_plugins):
            self._purge_plugin_modules(name)
        prefix = f"{self._module_namespace}."
        for key in list(sys.modules):
            if key == self._module_namespace or key.startswith(prefix):
                sys.modules.pop(key, None)
        importlib.invalidate_caches()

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
        self, name: str, entry_path: Path
    ) -> type[GenericPluginBase[HostAPI]]:
        """Import ``entry_path`` and return its concrete ``GenericPluginBase`` subclass."""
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
        sys.modules[module_name] = module
        self._imported_plugins.add(name)
        try:
            spec.loader.exec_module(module)
        except BaseException:
            self._purge_plugin_modules(name)
            raise

        for obj in vars(module).values():
            if (
                inspect.isclass(obj)
                and issubclass(obj, GenericPluginBase)
                and obj is not GenericPluginBase
                and obj.__module__ == module_name
            ):
                return obj
        self._purge_plugin_modules(name)
        raise ValueError(
            f"Plugin module '{name}' does not define a GenericPluginBase subclass"
        )

    def resolve_load_order(
        self, classes: Mapping[str, type[GenericPluginBase[HostAPI]]]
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

    async def load_all(self, directories: Iterable[Path]) -> list[str]:
        """Discover, order, instantiate, and load all plugins in ``directories``.

        :raises RuntimeError: When plugins are already loaded on this host instance.
        """
        async with self._lock:
            if self.plugins or self._load_order:
                raise RuntimeError(
                    "Plugins are already loaded; call unload_all() before loading again"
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
                    # Register ownership BEFORE on_load() so partial activation rolls back (SA-22).
                    self.plugins[name] = instance
                    self._load_order.append(name)
                    on_load = getattr(instance, "on_load", None)
                    if callable(on_load):
                        result = on_load()
                        if inspect.isawaitable(result):
                            await result
                    loaded.append(name)
            except BaseException:
                await self._unload_unlocked()
                raise
            return loaded

    async def unload_all(self) -> None:
        """Unload all loaded plugins in reverse load order and purge their modules."""
        async with self._lock:
            await self._unload_unlocked()

    async def _unload_unlocked(self) -> None:
        while self._load_order:
            name = self._load_order.pop()
            instance = self.plugins.pop(name, None)
            if instance is not None:
                on_unload = getattr(instance, "on_unload", None)
                if callable(on_unload):
                    try:
                        result = on_unload()
                        if inspect.isawaitable(result):
                            await result
                    except Exception:
                        logger.warning(
                            "Plugin '%s' on_unload failed", name, exc_info=True
                        )
            self._purge_plugin_modules(name)
        self._purge_all_imported_modules()
