# src/bedrock_server_manager/services/plugin_service.py
"""
Service managing plugin state mutations and configuration persistence.
"""

import asyncio
import copy
import json
from typing import TYPE_CHECKING, Any, Dict, Optional, cast

from pydantic import BaseModel, JsonValue, SecretStr, ValidationError
from pydantic_core import PydanticUndefined, to_jsonable_python

from ..state.models import PluginInfoState
from ..state.updates import UNSET, PluginUpdate, Unset
from ..utils.server import valid_server_names
from ..utils.threads import run_in_thread

MANAGED_CREDENTIALS_FILENAME = "credentials.json"

if TYPE_CHECKING:
    from ..db.storage import Storage
    from ..state.app_state import AppState


def _json_settings(value):
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, BaseModel):
        return _json_settings(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {key: _json_settings(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_settings(item) for item in value]
    return to_jsonable_python(value)


def _sanitize_credentials_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Ensure credential schema fields are write-only, masked, and free of default secrets."""
    sanitized = copy.deepcopy(schema)
    properties = sanitized.get("properties")
    if isinstance(properties, dict):
        for prop in properties.values():
            if not isinstance(prop, dict):
                continue
            prop["writeOnly"] = True
            if "default" in prop and prop["default"] is not None:
                prop.pop("default", None)
            if prop.get("type") == "string":
                prop.setdefault("format", "password")
            any_of = prop.get("anyOf")
            if isinstance(any_of, list):
                for branch in any_of:
                    if isinstance(branch, dict) and branch.get("type") == "string":
                        branch["writeOnly"] = True
                        branch.setdefault("format", "password")
    return sanitized


class PluginService:
    """Handle domain logic and mutations for application plugins."""

    def __init__(
        self,
        state: "AppState",
        storage: "Storage",
        *,
        config_dir: str | None = None,
    ):
        self.state = state
        self.storage = storage
        self.config_dir = config_dir
        self.settings_models: dict[str, type[BaseModel]] = {}
        self.global_settings_models: dict[str, type[BaseModel]] = {}
        self.server_settings_models: dict[str, type[BaseModel]] = {}
        self.credentials_models: dict[str, type[BaseModel]] = {}
        self._credential_locks: dict[str, asyncio.Lock] = {}
        storage.custom_settings_validator = self.validate_custom

    def _credential_lock(self, name: str) -> asyncio.Lock:
        lock = self._credential_locks.get(name)
        if lock is None:
            lock = asyncio.Lock()
            self._credential_locks[name] = lock
        return lock

    def _require_credentials_model(self, name: str) -> type[BaseModel]:
        from ..error import UserInputError

        model = self.credentials_models.get(name)
        if model is None or not model.model_fields:
            raise UserInputError(
                f"Plugin '{name}' does not declare a credentials model."
            )
        return model

    def _resolve_config_dir(self, config_dir: str | None) -> str:
        from ..error import ConfigurationError

        resolved = config_dir or self.config_dir
        if not resolved:
            raise ConfigurationError(
                "Configuration directory is required for plugin credential operations."
            )
        return resolved

    def get_credentials_schema(self, name: str) -> dict[str, Any] | None:
        """Return the sanitized write-only JSON schema for a plugin's ``credentials_model``."""
        model = self.credentials_models.get(name)
        if model is None or not model.model_fields:
            return None
        return _sanitize_credentials_schema(model.model_json_schema())

    def _read_stored_credentials(
        self, config_dir: str, name: str, model: type[BaseModel]
    ) -> tuple[dict[str, Any], Any]:
        from ..error import UserInputError
        from ..plugins.files import read_plugin_content, stat_plugin_file
        from ..plugins.settings import prune_dropped_fields

        try:
            raw = read_plugin_content(
                config_dir,
                name,
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
                format="json",
            )
            file_stat = stat_plugin_file(
                config_dir,
                name,
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
            )
            updated_at = file_stat.modified_at
        except FileNotFoundError:
            return {}, None

        if not isinstance(raw, dict):
            raise UserInputError(
                f"Stored credentials for plugin '{name}' must contain a JSON object."
            )
        pruned, _ = prune_dropped_fields(model, raw)
        return pruned, updated_at

    def _build_credentials_status(
        self,
        name: str,
        model: type[BaseModel],
        stored: dict[str, Any],
        updated_at: Any,
        *,
        include_schema: bool = True,
    ) -> dict[str, Any]:
        fields: dict[str, dict[str, bool]] = {}
        for field_name, field_info in model.model_fields.items():
            value = stored.get(field_name)
            is_configured = field_name in stored and value is not None and value != ""
            fields[field_name] = {
                "configured": is_configured,
                "required": field_info.is_required(),
            }
        required_names = [k for k, v in fields.items() if v["required"]]
        configured = (
            all(fields[k]["configured"] for k in required_names)
            if required_names
            else any(v["configured"] for v in fields.values())
        )
        result: dict[str, Any] = {
            "configured": configured,
            "fields": fields,
            "updated_at": updated_at,
        }
        if include_schema:
            result["credentials_schema"] = _sanitize_credentials_schema(
                model.model_json_schema()
            )
        return result

    async def get_credentials_status(
        self, name: str, *, config_dir: str | None = None
    ) -> dict[str, Any]:
        """Return configured/unset metadata and sanitized schema for a plugin's credentials."""
        model = self._require_credentials_model(name)
        resolved_dir = self._resolve_config_dir(config_dir)
        stored, updated_at = await run_in_thread(
            self._read_stored_credentials, resolved_dir, name, model
        )
        return self._build_credentials_status(
            name, model, stored, updated_at, include_schema=True
        )

    async def update_credentials(
        self,
        name: str,
        values: dict[str, Any],
        *,
        replace: bool = False,
        config_dir: str | None = None,
    ) -> dict[str, Any]:
        """Validate and atomically write or replace a plugin's managed credentials without returning secret values."""
        from ..error import UserInputError
        from ..plugins.files import write_plugin_content

        model = self._require_credentials_model(name)
        resolved_dir = self._resolve_config_dir(config_dir)
        if not isinstance(values, dict):
            raise UserInputError("Plugin credentials must contain an object.")

        unknown_fields = sorted(set(values) - set(model.model_fields))
        if unknown_fields:
            raise UserInputError(
                f"Unknown credential field(s) for plugin '{name}': {', '.join(unknown_fields)}."
            )

        async with self._credential_lock(name):
            existing: dict[str, Any] = {}
            if not replace:
                existing, _ = await run_in_thread(
                    self._read_stored_credentials, resolved_dir, name, model
                )

            candidate = dict(existing)
            for key, val in values.items():
                if val is None or val == "":
                    candidate.pop(key, None)
                else:
                    candidate[key] = val

            try:
                validated = model.model_validate_json(
                    json.dumps(candidate),
                    strict=True,
                    context={"plugin_name": name},
                )
            except ValidationError as error:
                fields = ", ".join(
                    ".".join(str(part) for part in item["loc"]) or "credentials"
                    for item in error.errors(
                        include_input=False, include_context=False
                    )[:10]
                )
                raise UserInputError(
                    f"Invalid credentials for plugin '{name}'. Check: {fields}."
                ) from None

            serialized = cast(dict[str, Any], _json_settings(validated))
            persisted = {
                k: v
                for k, v in serialized.items()
                if k in candidate and v is not None and v != ""
            }

            await run_in_thread(
                write_plugin_content,
                resolved_dir,
                name,
                MANAGED_CREDENTIALS_FILENAME,
                persisted,
                scope="credentials",
                format="json",
            )
            stored, updated_at = await run_in_thread(
                self._read_stored_credentials, resolved_dir, name, model
            )
            return self._build_credentials_status(
                name, model, stored, updated_at, include_schema=False
            )

    async def delete_credentials(
        self,
        name: str,
        *,
        field: str | None = None,
        config_dir: str | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Delete all managed credentials or a single credential field for a plugin."""
        from ..error import UserInputError
        from ..plugins.files import delete_plugin_file, write_plugin_content

        model = self._require_credentials_model(name)
        resolved_dir = self._resolve_config_dir(config_dir)
        if field is not None and field not in model.model_fields:
            raise UserInputError(
                f"Unknown credential field '{field}' for plugin '{name}'."
            )

        async with self._credential_lock(name):
            if field is None:
                deleted = await run_in_thread(
                    delete_plugin_file,
                    resolved_dir,
                    name,
                    MANAGED_CREDENTIALS_FILENAME,
                    scope="credentials",
                    missing_ok=True,
                )
            else:
                existing, _ = await run_in_thread(
                    self._read_stored_credentials, resolved_dir, name, model
                )
                if field not in existing:
                    deleted = False
                else:
                    existing.pop(field, None)
                    deleted = True
                    if not existing:
                        await run_in_thread(
                            delete_plugin_file,
                            resolved_dir,
                            name,
                            MANAGED_CREDENTIALS_FILENAME,
                            scope="credentials",
                            missing_ok=True,
                        )
                    else:
                        await run_in_thread(
                            write_plugin_content,
                            resolved_dir,
                            name,
                            MANAGED_CREDENTIALS_FILENAME,
                            existing,
                            scope="credentials",
                            format="json",
                        )

            stored, updated_at = await run_in_thread(
                self._read_stored_credentials, resolved_dir, name, model
            )
            return deleted, self._build_credentials_status(
                name, model, stored, updated_at, include_schema=False
            )

    def _models(self, scope: str) -> dict[str, type[BaseModel]]:
        from ..error import UserInputError

        if scope not in ("plugin", "global", "server"):
            raise UserInputError("Unknown plugin settings scope")
        return {
            "plugin": self.settings_models,
            "global": self.global_settings_models,
            "server": self.server_settings_models,
        }[scope]

    def _server(self, server_name):
        from ..error import UserInputError

        record = self.state.servers.get(server_name) if server_name else None
        if record is None:
            raise UserInputError("Choose an existing server")
        return record

    def get_settings(self, name: str, scope="plugin", server_name=None) -> dict:
        from ..error import UserInputError

        model = self._models(scope).get(name)
        if scope == "plugin":
            raw: Any = self.state.settings.plugin_settings.get(name, {})
        else:
            if model is None:
                raise UserInputError("Plugin does not declare this settings scope")
            custom = (
                self._server(server_name).custom
                if scope == "server"
                else self.state.settings.custom
            )
            raw = custom.get(name, {})
        if not isinstance(raw, dict):
            raise UserInputError("Plugin settings namespace must contain an object")
        values = copy.deepcopy(raw)
        if model is not None:
            from ..plugins.settings import prune_dropped_fields

            values, _ = prune_dropped_fields(model, values)
            for key, field in model.model_fields.items():
                if key not in values:
                    default = field.get_default(
                        call_default_factory=True, validated_data=values
                    )
                    if default is not PydanticUndefined:
                        values[key] = default
            # Convert enum/default factory values to the JSON contract.
            values = _json_settings(values)
        return values

    def get_settings_schema(self, name: str, scope="plugin") -> dict | None:
        model = self._models(scope).get(name)
        if model is None:
            return None
        schema = model.model_json_schema()

        def choices(node):
            if isinstance(node, dict):
                if node.get("x-bsm-server-name"):
                    node["enum"] = valid_server_names(self.state)
                for child in node.values():
                    choices(child)
            elif isinstance(node, list):
                for child in node:
                    choices(child)

        choices(schema)
        return schema

    def validate_settings(
        self, name: str, values: dict, scope="plugin", server_name=None
    ) -> dict:
        from ..error import UserInputError

        model = self._models(scope).get(name)
        if model is None:
            return copy.deepcopy(values)
        try:
            return cast(
                dict,
                _json_settings(
                    model.model_validate_json(
                        json.dumps(values),
                        strict=True,
                        context={
                            "server_names": valid_server_names(self.state),
                            "server_name": server_name,
                            "plugin_name": name,
                        },
                    )
                ),
            )
        except ValidationError as error:
            fields = ", ".join(
                ".".join(str(part) for part in item["loc"]) or "settings"
                for item in error.errors(include_input=False, include_context=False)[
                    :10
                ]
            )
            raise UserInputError(
                f"Invalid settings for plugin '{name}'. Check: {fields}."
            ) from error

    def validate_custom(self, scope, before, after, server_name=None):
        from ..error import UserInputError
        from ..state.models import json_equal

        checked = copy.deepcopy(after)
        for name in self._models(scope):
            if name not in checked or (
                name in before and json_equal(before[name], checked[name])
            ):
                continue
            if not isinstance(checked[name], dict):
                raise UserInputError(f"Plugin '{name}' settings must contain an object")
            checked[name] = self.validate_settings(
                name, checked[name], scope, server_name
            )
        return checked

    async def replace_settings(
        self, name: str, settings: dict, scope="plugin", server_name=None
    ) -> None:
        if scope != "plugin":
            # Validate before entering the normal storage transaction; the boundary
            # validates again against the latest committed namespace.
            from ..error import UserInputError

            if self._models(scope).get(name) is None:
                raise UserInputError("Plugin does not declare this settings scope")
            if scope == "server":
                self._server(server_name)
            checked = self.validate_settings(name, settings, scope, server_name)
            if scope == "global":
                from .settings_service import SettingsService

                await SettingsService(
                    self.state, self.storage, plugin_service=self
                ).update_setting(f"custom.{name}", checked)
            else:
                from .server_service import ServerService

                await ServerService(self.state, self.storage).update_setting(
                    server_name, f"custom.{name}", checked
                )
            return

        def mutate(candidate):
            values = candidate.plugin_settings
            values[name] = self.validate_settings(name, settings)
            candidate.set("plugin_settings", values)

        await self.storage.commit_settings(self.state, mutate)

    def get_plugin_state(self, plugin_name: str) -> Optional[PluginInfoState]:
        """Return a plugin state model snapshot."""
        plugin = self.state.plugins.get(plugin_name)
        if plugin:
            res: PluginInfoState = plugin.model_copy()
            return res
        return None

    async def register_or_update_plugin(
        self,
        plugin_name: str,
        enabled: Optional[bool] = None,
        version: str | None | Unset = UNSET,
        author: str | None | Unset = UNSET,
        settings: Optional[Dict[str, JsonValue]] = None,
    ) -> PluginInfoState:
        """Register or updates a plugin state record and commits it to storage."""
        values: dict[str, object] = {"plugin_name": plugin_name}
        if enabled is not None:
            values["enabled"] = enabled
        for name, value in (
            ("version", version),
            ("author", author),
        ):
            if value is not UNSET:
                values[name] = value
        return await self.apply_update(
            PluginUpdate.model_validate(values), settings=settings
        )

    async def apply_update(
        self, request: PluginUpdate, *, settings: dict[str, JsonValue] | None = None
    ) -> PluginInfoState:
        request = PluginUpdate.model_validate(request)
        name = request.plugin_name
        async with self.storage.write_lock:
            async with self.state.plugins.get_lock(name):
                async with self.state.settings.get_lock("global"):
                    existing = self.state.plugins.get(name)
                    data = existing.model_dump() if existing else {"enabled": True}
                    data.update(request.model_dump(exclude_unset=True))
                    plugin = PluginInfoState.model_validate(data)
                    candidate = None
                    if settings is not None:
                        candidate = type(self.state.settings).model_validate(
                            self.state.settings.model_dump()
                        )
                        values = candidate.plugin_settings
                        values[name] = self.validate_settings(name, settings)
                        candidate.set("plugin_settings", values)
                    async with self.storage.transaction() as session:
                        await self.storage.plugin_repo.save_plugin(session, plugin)
                        if candidate is not None:
                            await self.storage.settings_repo.save_settings(
                                session, candidate.to_dict()
                            )
                    self.state.plugins.publish(plugin)
                    if candidate is not None:
                        candidate.clear_dirty()
                        self.state.settings = candidate
        return plugin

    def get_setting(
        self, plugin_name: str, key: str | None, scope="plugin", server_name=None
    ):
        """Read only the calling plugin's persisted JSON settings."""
        value: Any = self.get_settings(plugin_name, scope, server_name)
        if key is None:
            return value
        for part in key.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value

    async def set_setting(
        self,
        plugin_name: str,
        key: str | None,
        value: JsonValue,
        scope="plugin",
        server_name=None,
    ) -> None:
        from ..error import UserInputError

        if key is None:
            if not isinstance(value, dict):
                raise UserInputError("Plugin settings must contain an object")
            await self.replace_settings(plugin_name, value, scope, server_name)
            return
        parts = key.split(".")
        if any(not part or part.startswith("_") or "__" in part for part in parts):
            raise UserInputError("Invalid plugin setting key.")

        if scope != "plugin":
            # Apply a field update inside the transaction to avoid losing sibling writes.
            self.get_settings(plugin_name, scope, server_name)
            if scope == "global":
                from .settings_service import SettingsService

                await SettingsService(
                    self.state, self.storage, plugin_service=self
                ).update_setting(f"custom.{plugin_name}.{key}", value)
            else:
                from .server_service import ServerService

                await ServerService(self.state, self.storage).update_setting(
                    server_name, f"custom.{plugin_name}.{key}", value
                )
            return

        def mutate(candidate):
            values = candidate.get("plugin_settings", {})
            values[plugin_name] = self.get_settings(plugin_name)
            current = values[plugin_name]
            for part in parts[:-1]:
                child = current.setdefault(part, {})
                if not isinstance(child, dict):
                    raise UserInputError("Plugin setting path conflicts with a value.")
                current = child
            current[parts[-1]] = value
            values[plugin_name] = self.validate_settings(
                plugin_name, values[plugin_name]
            )
            candidate.set("plugin_settings", values)

        await self.storage.commit_settings(self.state, mutate)
