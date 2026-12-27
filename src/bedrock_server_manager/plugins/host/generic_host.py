"""Generic, host-agnostic plugin discovery, dependency ordering, and lifecycle host."""

from __future__ import annotations

import importlib.util
import inspect
import logging
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Generic, TypeVar

from ..sdk.generic import GenericPluginBase

HostAPI = TypeVar("HostAPI")
logger = logging.getLogger(__name__)


class GenericPluginHost(Generic[HostAPI]):
    """Discover, dependency-order, load, and unload :class:`GenericPluginBase` plugins.

    Completely independent of Bedrock Server Manager's ``AppAPI``, web routers,
    or database storage so any Python application can embed it directly.
    """

    def __init__(
        self,
        *,
        api_factory: Callable[[str], HostAPI],
        logger_factory: Callable[[str], logging.Logger] | None = None,
        module_namespace: str = "bsm_vendored_plugins",
    ) -> None:
        self._api_factory = api_factory
        self._logger_factory = logger_factory or (
            lambda name: logging.getLogger(f"plugin.{name}")
        )
        self._module_namespace = module_namespace
        self.plugins: dict[str, GenericPluginBase[HostAPI]] = {}
        self._load_order: list[str] = []

    @property
    def load_order(self) -> tuple[str, ...]:
        """Plugin names currently loaded, in dependency order."""
        return tuple(self._load_order)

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
        module_name = f"{self._module_namespace}.{name}"
        spec = importlib.util.spec_from_file_location(module_name, str(entry_path))
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not create module spec for plugin '{name}'")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(module_name, None)
            raise

        for obj in vars(module).values():
            if (
                inspect.isclass(obj)
                and issubclass(obj, GenericPluginBase)
                and obj is not GenericPluginBase
                and obj.__module__ == module_name
            ):
                return obj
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
        """Discover, order, instantiate, and load all plugins in ``directories``."""
        discovered = self.discover(directories)
        classes = {
            name: self.load_plugin_class(name, path)
            for name, path in discovered.items()
        }
        order = self.resolve_load_order(classes)
        loaded: list[str] = []
        try:
            for name in order:
                cls = classes[name]
                instance = cls(
                    name, self._api_factory(name), self._logger_factory(name)
                )
                on_load = getattr(instance, "on_load", None)
                if callable(on_load):
                    result = on_load()
                    if inspect.isawaitable(result):
                        await result
                self.plugins[name] = instance
                self._load_order.append(name)
                loaded.append(name)
        except BaseException:
            await self.unload_all()
            raise
        return loaded

    async def unload_all(self) -> None:
        """Unload all loaded plugins in reverse load order."""
        while self._load_order:
            name = self._load_order.pop()
            instance = self.plugins.pop(name, None)
            if instance is None:
                continue
            on_unload = getattr(instance, "on_unload", None)
            if callable(on_unload):
                try:
                    result = on_unload()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.warning("Plugin '%s' on_unload failed", name, exc_info=True)
            sys.modules.pop(f"{self._module_namespace}.{name}", None)
