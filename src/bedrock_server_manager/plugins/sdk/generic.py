"""Generic, host-agnostic plugin base class for reusable plugin runtimes."""

from __future__ import annotations

from abc import ABC
from logging import Logger
from pathlib import Path
from typing import Any, ClassVar, Generic, List, TypeVar

from pydantic import BaseModel

HostAPI = TypeVar("HostAPI")


class GenericPluginBase(ABC, Generic[HostAPI]):
    """Base class for plugins bound to an arbitrary host API type.

    Subclasses can be vendored and executed in any host application without
    importing Bedrock Server Manager's concrete ``AppAPI`` or request models.
    """

    settings_model: ClassVar[type[BaseModel] | None] = None
    global_settings_model: ClassVar[type[BaseModel] | None] = None
    server_settings_model: ClassVar[type[BaseModel] | None] = None
    credentials_model: ClassVar[type[BaseModel] | None] = None

    name: str = "N/A"
    version: str = "N/A"
    author: str = "N/A"
    description: str = ""
    license: str = ""
    dependencies: List[str] = []
    optional_dependencies: List[str] = []

    permissions: ClassVar[list[str]] = []
    router: Any = None
    routers: List[Any] = []
    static_mounts: List[tuple[str, Path, str]] = []
    http_permissions: List[tuple[str, str, list[str]]] = []
    scheduled_apis: List[dict[str, Any]] = []

    def __init__(self, plugin_name: str, api: HostAPI, logger: Logger) -> None:
        self._plugin_id: str = plugin_name
        class_name = getattr(self.__class__, "name", "N/A")
        self.name = (
            class_name
            if isinstance(class_name, str) and class_name != "N/A"
            else plugin_name
        )
        self.api: HostAPI = api
        self.logger: Logger = logger

    def on_load(self, **kwargs: Any) -> Any:
        """Called when the plugin is loaded by the host runtime."""
        return None

    def on_unload(self, **kwargs: Any) -> Any:
        """Called when the plugin is unloaded by the host runtime."""
        return None
