# bedrock_server_manager/plugins/plugin_base.py
"""Plugin base class and extension hooks."""

from abc import ABC
from logging import Logger
from pathlib import Path
from typing import Any, ClassVar, List, cast

from pydantic import BaseModel

from ..error import UserInputError
from ..logging import log_operation_error
from ..models import (
    GetGlobalSettingRequest,
    GetPluginSettingRequest,
    GetServerRunningStatusRequest,
    GetServerSettingRequest,
    SetCustomGlobalSettingRequest,
    SetCustomGlobalSettingResponse,
    SetPluginSettingRequest,
    SetPluginSettingResponse,
    SetServerCustomValueRequest,
    SetServerCustomValueResponse,
)
from .api_bridge import AppAPI


class PluginBase(ABC):
    """Base class for plugins with a version, scoped API and logger.

    Declare event handlers with ``@app_event``, periodic tasks with ``@task_loop``,
    scheduled tasks with ``@scheduled_task``, diagnostic providers with
    ``@diagnostic_provider``, and WebSocket data providers with ``@data_provider``.

    Declarative extension attributes (``router``, ``routers``, ``static_mounts``,
    ``http_permissions``, ``scheduled_apis``) are discovered and registered
    automatically after ``on_load`` completes.
    """

    # Class attribute: version
    # All plugins *must* override this class attribute with their specific version string.
    # Example: version = "1.2.3"
    # The PluginManager uses this for display and potentially for compatibility.
    # If not defined by a subclass, it will default to "N/A" during instantiation,
    # but the PluginManager's synchronization step enforces its presence for a plugin
    # to be considered valid and loadable.
    settings_model: ClassVar[type[BaseModel] | None] = None
    global_settings_model: ClassVar[type[BaseModel] | None] = None
    server_settings_model: ClassVar[type[BaseModel] | None] = None
    credentials_model: ClassVar[type[BaseModel] | None] = None

    name: str = "N/A"  # Optional class attribute for a friendly display name.
    version: str = "N/A"  # Default placeholder, should be overridden.
    author: str = "N/A"  # Optional class attribute for plugin author information.
    description: str = ""  # Optional class attribute for plugin description.
    license: str = (
        ""  # Optional SPDX license identifier (e.g., "MIT", "AGPL-3.0-or-later").
    )
    dependencies: List[str] = (
        []
    )  # Optional list of required plugin names (strings) to load before this plugin.
    optional_dependencies: List[str] = (
        []
    )  # Optional list of optional plugin names (strings) to load before this plugin, if they are enabled.

    # Standardized declarative extension attributes:
    permissions: ClassVar[list[str]] = []
    router: Any = None
    routers: List[Any] = []
    static_mounts: List[tuple[str, "Path", str]] = []
    http_permissions: List[tuple[str, str, list[str]]] = []
    scheduled_apis: List[dict[str, Any]] = []

    def __init__(self, plugin_name: str, api: AppAPI, logger: Logger):
        """Bind this plugin to its name, scoped API and logger."""
        # Use class property name if provided, else fallback to module name
        self._plugin_id: str = plugin_name
        class_name = getattr(self.__class__, "name", "N/A")
        self.name: str = class_name if class_name != "N/A" else plugin_name
        from .scopes import normalize_permissions

        self._capability_permissions = normalize_permissions(self.permissions)
        self.api: AppAPI = api
        self.logger: Logger = logger

        # Retrieve the version from the class attribute of the concrete plugin.
        # This ensures that `self.version` reflects the version defined by the
        # actual plugin class, not the "N/A" placeholder from PluginBase.
        # The PluginManager's validation step should ensure `cls.version` exists
        # and is valid before instantiation.
        class_version = getattr(self.__class__, "version", "N/A")
        if class_version == "N/A" and self.__class__ is not PluginBase:
            # This situation should ideally be caught by PluginManager's validation,
            # but log a warning if a concrete plugin instance somehow ends up with N/A.
            self.logger.warning(
                "Plugin '%s' class is missing a 'version' attribute or it's 'N/A'. This should be defined in the plugin class.",
                self.name,
            )
        self.version: str = class_version

        # Construction precedes on_load; activation is reported by the manager.
        self.logger.debug("Plugin '%s' v%s initialized.", self.name, self.version)

    async def get_plugin_setting(
        self,
        key: str,
        default: Any = None,
        *,
        scope="plugin",
        server_name: str | None = None,
    ) -> Any:
        """Return a setting specific to this plugin.

        :param key: The setting key.
        :param default: The default value to return if the setting is not found.

        :returns: The setting value or the default.
        """
        result = await self.api.plugins.get_plugin_setting(
            request=GetPluginSettingRequest(
                key=key, scope=scope, server_name=server_name
            )
        )
        if result and result.status == "success":
            value = result.value
            if value is not None:
                return value
        return default

    async def set_plugin_setting(
        self, key: str, value: Any, *, scope="plugin", server_name: str | None = None
    ) -> SetPluginSettingResponse:
        """Save a setting specific to this plugin.

        :param key: The setting key.
        :param value: The value to save.

        :returns: The validated result of the save operation.
        """
        return cast(
            SetPluginSettingResponse,
            await self.api.plugins.set_plugin_setting(
                request=SetPluginSettingRequest(
                    key=key, value=value, scope=scope, server_name=server_name
                )
            ),
        )

    async def get_plugin_settings(
        self, *, scope="plugin", server_name: str | None = None
    ) -> dict:
        """Read the caller's effective settings for one scope, including defaults."""
        result = await self.api.plugins.get_plugin_setting(
            request=GetPluginSettingRequest(scope=scope, server_name=server_name)
        )
        return cast(dict, result.value)

    async def set_plugin_settings(
        self, values: dict, *, scope="plugin", server_name: str | None = None
    ) -> SetPluginSettingResponse:
        """Atomically replace the caller's settings namespace after validation."""
        return cast(
            SetPluginSettingResponse,
            await self.api.plugins.set_plugin_setting(
                request=SetPluginSettingRequest(
                    value=values, scope=scope, server_name=server_name
                )
            ),
        )

    async def get_plugin_credentials(self) -> Any:
        """Load and validate this plugin's declarative ``credentials_model`` from secured credential storage.

        Returns a validated instance of :attr:`credentials_model` (preserving
        ``SecretStr`` fields), or ``None`` if stored credentials do not satisfy
        the declared model.
        """
        import json

        from pydantic import ValidationError

        from ..credentials.plugins import (
            MANAGED_CREDENTIALS_FILENAME,
            _field_lookup_maps,
            _normalize_for_validation,
        )
        from .settings import prune_dropped_fields

        model = self.credentials_model
        if model is None:
            raise UserInputError(
                f"Plugin '{self._plugin_id}' does not declare a credentials_model."
            )

        try:
            raw = await self.api.runtime.read_plugin_file(
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
                format="json",
            )
        except FileNotFoundError:
            raw = {}

        if not isinstance(raw, dict):
            raise UserInputError(
                "Stored plugin credentials must contain a JSON object."
            )

        accepted_to_canonical, _ = _field_lookup_maps(model)
        normalized = {
            accepted_to_canonical[k]: v
            for k, v in raw.items()
            if k in accepted_to_canonical
        }
        pruned, _ = prune_dropped_fields(model, normalized)
        validation_payload = _normalize_for_validation(model, pruned)
        try:
            return model.model_validate_json(
                json.dumps(validation_payload),
                strict=True,
                context={"plugin_name": self._plugin_id},
            )
        except ValidationError:
            return None

    async def has_plugin_credentials(self) -> bool:
        """Return whether this plugin's declared ``credentials_model`` has valid stored credentials."""
        from ..credentials.plugins import (
            MANAGED_CREDENTIALS_FILENAME,
            _field_lookup_maps,
            evaluate_credentials_status,
        )
        from .settings import prune_dropped_fields

        model = self.credentials_model
        if model is None or not model.model_fields:
            return False

        try:
            raw = await self.api.runtime.read_plugin_file(
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
                format="json",
            )
        except FileNotFoundError:
            return False

        if not isinstance(raw, dict):
            return False

        accepted_to_canonical, _ = _field_lookup_maps(model)
        normalized = {
            accepted_to_canonical[k]: v
            for k, v in raw.items()
            if k in accepted_to_canonical
        }
        pruned, _ = prune_dropped_fields(model, normalized)
        evaluated = evaluate_credentials_status(
            self._plugin_id, model, pruned, None, include_schema=False
        )
        return bool(evaluated["configured"])

    async def ensure_plugin_credentials(self) -> Any:
        """Auto-generate any unset ``auto_init=True`` credential fields and return the validated model."""
        if self.credentials_model is None:
            raise UserInputError(
                f"Plugin '{self._plugin_id}' does not declare a credentials_model."
            )
        return await self.api.runtime.ensure_plugin_credentials()

    async def regenerate_plugin_credential(self, field_name: str) -> Any:
        """Regenerate one declarative generatable credential field and return its new ``SecretStr``."""
        if self.credentials_model is None:
            raise UserInputError(
                f"Plugin '{self._plugin_id}' does not declare a credentials_model."
            )
        return await self.api.runtime.regenerate_plugin_credential(field_name)

    async def get_custom_setting(
        self,
        key: str,
        default: Any = None,
        *,
        server_name: str | None = None,
    ) -> Any:
        """Read a shared value from global or per-server ``custom.*`` settings.

        Unlike :meth:`get_plugin_setting`, keys are not prefixed with this
        plugin's name so plugins can share settings under a common namespace.
        Requires ``settings:read`` for global settings or ``servers:read``
        when ``server_name`` is provided.
        """
        normalized = key.strip().removeprefix("custom.")
        if not normalized:
            raise UserInputError("Custom setting key must be a non-empty string.")
        full_key = f"custom.{normalized}"
        if server_name is not None:
            result: Any = await self.api.server.get_setting(
                request=GetServerSettingRequest(server_name=server_name, key=full_key)
            )
        else:
            result = await self.api.settings.get_global_setting(
                request=GetGlobalSettingRequest(key=full_key)
            )
        if result and result.status == "success" and result.value is not None:
            return result.value
        return default

    async def set_custom_setting(
        self,
        key: str,
        value: Any,
        *,
        server_name: str | None = None,
    ) -> SetCustomGlobalSettingResponse | SetServerCustomValueResponse:
        """Save a shared value under global or per-server ``custom.*`` settings.

        Unlike :meth:`set_plugin_setting`, keys are not prefixed with this
        plugin's name so plugins can share settings under a common namespace.
        Requires ``settings:manage`` for global settings or ``servers:configure``
        when ``server_name`` is provided.
        """
        normalized = key.strip().removeprefix("custom.")
        if not normalized:
            raise UserInputError("Custom setting key must be a non-empty string.")
        if server_name is not None:
            return cast(
                SetServerCustomValueResponse,
                await self.api.server.set_custom_value(
                    request=SetServerCustomValueRequest(
                        server_name=server_name, key=normalized, value=value
                    )
                ),
            )
        return cast(
            SetCustomGlobalSettingResponse,
            await self.api.settings.set_custom_global_setting(
                request=SetCustomGlobalSettingRequest(key=normalized, value=value)
            ),
        )

    async def _is_server_running(self, server_name: str) -> bool:
        """Check if a server is currently running via the API."""
        try:
            response = await self.api.system.get_server_running_status(
                request=GetServerRunningStatusRequest(server_name=server_name)
            )
            if response and response.status == "success":
                return bool(response.is_running)

            self.logger.warning(
                "Could not determine running status for '%s'.",
                server_name,
            )
        except AttributeError:
            self.logger.error(
                "API is missing 'get_server_running_status'. Cannot check server status."
            )
        except Exception as e:
            log_operation_error(
                self.logger,
                "Error checking server status for '%s': %s",
                server_name,
                e,
                error=e,
            )
        return False
