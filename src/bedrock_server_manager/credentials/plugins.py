"""Managed declarative plugin credentials store, schema sanitization, and generation."""

from __future__ import annotations

import asyncio
import copy
import json
import typing
from contextlib import nullcontext
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Literal, cast

from pydantic import BaseModel, SecretBytes, SecretStr, ValidationError
from pydantic_core import to_jsonable_python

from ..error import ConfigurationError, UserInputError
from ..utils.threads import run_in_thread
from .generators import GeneratedSecret, extract_generated_secret_spec

if TYPE_CHECKING:
    from ..context import AppContext

MANAGED_CREDENTIALS_FILENAME = "credentials.json"
CredentialReadiness = Literal["unconfigured", "incomplete", "invalid", "configured"]


def _annotation_contains_secret_bytes(
    annotation: Any, seen: set[int] | None = None
) -> bool:
    """Return True if a type annotation references ``SecretBytes`` at any depth."""
    if annotation is None:
        return False
    if seen is None:
        seen = set()
    obj_id = id(annotation)
    if obj_id in seen:
        return False
    seen.add(obj_id)

    if annotation is SecretBytes:
        return True
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return any(
            _annotation_contains_secret_bytes(field.annotation, seen)
            for field in annotation.model_fields.values()
        )
    origin = typing.get_origin(annotation)
    if origin is SecretBytes:
        return True
    for arg in typing.get_args(annotation):
        if _annotation_contains_secret_bytes(arg, seen):
            return True
    return False


def _annotation_accepts_str(annotation: Any) -> bool:
    """Return True if a field annotation accepts ``str`` or ``SecretStr``."""
    if annotation in (str, SecretStr, Any):
        return True
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        args = typing.get_args(annotation)
        return _annotation_accepts_str(args[0]) if args else False
    if origin in (typing.Union, getattr(typing, "UnionType", type(int | str))):
        return any(
            _annotation_accepts_str(arg)
            for arg in typing.get_args(annotation)
            if arg is not type(None)
        )
    return False


def validate_credentials_model(model: type[BaseModel]) -> None:
    """Validate that a plugin ``credentials_model`` uses supported field types."""
    for field_name, field_info in model.model_fields.items():
        if _annotation_contains_secret_bytes(field_info.annotation):
            raise ConfigurationError(
                f"Credential field '{field_name}' uses SecretBytes, which is not supported "
                "in credentials_model; use SecretStr instead."
            )
        spec = extract_generated_secret_spec(field_info)
        if spec is not None and not _annotation_accepts_str(field_info.annotation):
            raise ConfigurationError(
                f"Generatable credential field '{field_name}' must be typed as SecretStr or str."
            )


def serialize_credentials_value(value: Any) -> Any:
    """Recursively unwrap ``SecretStr`` values for private JSON persistence."""
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, SecretBytes):
        raise ConfigurationError(
            "SecretBytes is not supported in credentials_model; use SecretStr instead."
        )
    if isinstance(value, BaseModel):
        return serialize_credentials_value(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {key: serialize_credentials_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize_credentials_value(item) for item in value]
    return to_jsonable_python(value)


def _schema_key(field_name: str, field_info: Any) -> str:
    """Return the external schema key for a Pydantic field (alias if set, else field name)."""
    if isinstance(field_info.alias, str) and field_info.alias:
        return field_info.alias
    return field_name


def _field_lookup_maps(
    model: type[BaseModel],
) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(accepted_key -> canonical_name, canonical_name -> schema_key)``."""
    accepted_to_canonical: dict[str, str] = {}
    canonical_to_schema: dict[str, str] = {}
    for field_name, field_info in model.model_fields.items():
        schema_name = _schema_key(field_name, field_info)
        canonical_to_schema[field_name] = schema_name
        accepted_to_canonical[field_name] = field_name
        if isinstance(field_info.alias, str) and field_info.alias:
            accepted_to_canonical[field_info.alias] = field_name
        if isinstance(field_info.validation_alias, str) and field_info.validation_alias:
            accepted_to_canonical[field_info.validation_alias] = field_name
    return accepted_to_canonical, canonical_to_schema


def _normalize_for_validation(
    model: type[BaseModel], canonical_data: dict[str, Any]
) -> dict[str, Any]:
    """Map canonical Python field names to the keys expected by ``model_validate_json``."""
    payload: dict[str, Any] = {}
    for field_name, field_info in model.model_fields.items():
        if field_name not in canonical_data:
            continue
        val_key = (
            field_info.validation_alias
            if isinstance(field_info.validation_alias, str)
            and field_info.validation_alias
            else (
                field_info.alias
                if isinstance(field_info.alias, str) and field_info.alias
                else field_name
            )
        )
        payload[val_key] = canonical_data[field_name]
    return payload


def _sanitize_schema_node(node: Any, *, is_property: bool = False) -> None:
    """Recursively strip defaults/examples and apply write-only password hints."""
    if not isinstance(node, dict):
        return

    if "default" in node and node["default"] is not None:
        node.pop("default", None)
    node.pop("examples", None)
    node.pop("example", None)
    if "const" in node and node["const"] is not None:
        node.pop("const", None)

    if is_property:
        node["writeOnly"] = True
        if node.get("type") == "string":
            node.setdefault("format", "password")

    for defs_key in ("$defs", "definitions"):
        defs = node.get(defs_key)
        if isinstance(defs, dict):
            for def_schema in defs.values():
                _sanitize_schema_node(def_schema, is_property=False)

    for props_key in ("properties", "patternProperties"):
        props = node.get(props_key)
        if isinstance(props, dict):
            for prop_schema in props.values():
                _sanitize_schema_node(prop_schema, is_property=True)

    additional = node.get("additionalProperties")
    if isinstance(additional, dict):
        _sanitize_schema_node(additional, is_property=True)

    items = node.get("items")
    if isinstance(items, dict):
        _sanitize_schema_node(items, is_property=True)
    elif isinstance(items, list):
        for item in items:
            _sanitize_schema_node(item, is_property=True)

    prefix_items = node.get("prefixItems")
    if isinstance(prefix_items, list):
        for item in prefix_items:
            _sanitize_schema_node(item, is_property=True)

    for branch_key in ("anyOf", "oneOf", "allOf"):
        branches = node.get(branch_key)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, dict):
                    branch_is_prop = is_property and branch.get("type") != "null"
                    _sanitize_schema_node(branch, is_property=branch_is_prop)

    for sub_key in ("not", "if", "then", "else"):
        sub = node.get(sub_key)
        if isinstance(sub, dict):
            _sanitize_schema_node(sub, is_property=is_property)


def sanitize_credentials_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Generate and recursively sanitize a write-only JSON Schema for ``credentials_model``."""
    sanitized = copy.deepcopy(model.model_json_schema())
    _sanitize_schema_node(sanitized, is_property=False)

    properties = sanitized.get("properties")
    if isinstance(properties, dict):
        for field_name, field_info in model.model_fields.items():
            spec = extract_generated_secret_spec(field_info)
            if spec is None:
                continue
            key = _schema_key(field_name, field_info)
            prop = properties.get(key)
            if isinstance(prop, dict):
                prop["x-bsm-generate"] = spec.to_schema_metadata()
    return sanitized


def _is_value_set(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value != ""
    return True


def evaluate_credentials_status(
    plugin_id: str,
    model: type[BaseModel],
    stored: dict[str, Any],
    updated_at: datetime | None,
    *,
    include_schema: bool = True,
) -> dict[str, Any]:
    """Evaluate unified readiness status and per-field metadata for stored credentials."""
    _, canonical_to_schema = _field_lookup_maps(model)
    fields: dict[str, dict[str, Any]] = {}
    any_stored = False
    missing_required = False

    for field_name, field_info in model.model_fields.items():
        schema_name = canonical_to_schema[field_name]
        value = stored.get(field_name)
        is_set = field_name in stored and _is_value_set(value)
        if is_set:
            any_stored = True
        is_req = field_info.is_required()
        if is_req and not is_set:
            missing_required = True
        spec = extract_generated_secret_spec(field_info)
        fields[schema_name] = {
            "configured": is_set,
            "required": is_req,
            "generatable": spec is not None,
            "generator_kind": spec.kind if spec is not None else None,
            "auto_init": spec.auto_init if spec is not None else False,
            "reveal_once": spec.reveal_once if spec is not None else False,
        }

    if not any_stored:
        readiness: CredentialReadiness = "unconfigured"
    elif missing_required:
        readiness = "incomplete"
    else:
        validation_payload = _normalize_for_validation(model, stored)
        try:
            model.model_validate_json(
                json.dumps(validation_payload),
                strict=True,
                context={"plugin_name": plugin_id},
            )
            readiness = "configured"
        except ValidationError:
            readiness = "invalid"

    result: dict[str, Any] = {
        "status": readiness,
        "configured": readiness == "configured",
        "fields": fields,
        "updated_at": updated_at,
    }
    if include_schema:
        result["credentials_schema"] = sanitize_credentials_schema(model)
    return result


class PluginCredentialsStore:
    """Central store for declarative plugin credentials and secret generation."""

    def __init__(
        self,
        context: "AppContext",
        *,
        models_provider: Callable[[], dict[str, type[BaseModel]]],
        lifecycle_lock_provider: Callable[[], Any] | None = None,
    ):
        self.context = context
        self._models_provider = models_provider
        self._lifecycle_lock_provider = lifecycle_lock_provider
        self._locks: dict[str, asyncio.Lock] = {}

    def _plugin_lock(self, plugin_id: str) -> asyncio.Lock:
        lock = self._locks.get(plugin_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[plugin_id] = lock
        return lock

    def _lifecycle_lock(self) -> Any:
        if self._lifecycle_lock_provider is not None:
            lock = self._lifecycle_lock_provider()
            if lock is not None:
                return lock
        return nullcontext()

    def _require_model(self, plugin_id: str) -> type[BaseModel]:
        models = self._models_provider()
        model = models.get(plugin_id)
        if model is None or not model.model_fields:
            raise UserInputError(
                f"Plugin '{plugin_id}' does not declare a credentials model."
            )
        validate_credentials_model(model)
        return model

    def has_model(self, plugin_id: str) -> bool:
        """Return whether ``plugin_id`` currently declares a non-empty ``credentials_model``."""
        model = self._models_provider().get(plugin_id)
        return model is not None and bool(model.model_fields)

    def get_schema(self, plugin_id: str) -> dict[str, Any] | None:
        """Return the recursively sanitized JSON Schema for a plugin's ``credentials_model``."""
        model = self._models_provider().get(plugin_id)
        if model is None or not model.model_fields:
            return None
        return sanitize_credentials_schema(model)

    def _read_stored_sync(
        self, config_dir: str, plugin_id: str, model: type[BaseModel]
    ) -> tuple[dict[str, Any], datetime | None]:
        from ..plugins.files import read_plugin_content, stat_plugin_file
        from ..plugins.settings import prune_dropped_fields

        try:
            raw = read_plugin_content(
                config_dir,
                plugin_id,
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
                format="json",
            )
            file_stat = stat_plugin_file(
                config_dir,
                plugin_id,
                MANAGED_CREDENTIALS_FILENAME,
                scope="credentials",
            )
            updated_at = file_stat.modified_at
        except FileNotFoundError:
            return {}, None

        if not isinstance(raw, dict):
            raise UserInputError(
                f"Stored credentials for plugin '{plugin_id}' must contain a JSON object."
            )

        accepted_to_canonical, _ = _field_lookup_maps(model)
        normalized: dict[str, Any] = {}
        for key, value in raw.items():
            canonical = accepted_to_canonical.get(key)
            if canonical is not None:
                normalized[canonical] = value
        pruned, _ = prune_dropped_fields(model, normalized)
        return pruned, updated_at

    async def _emit_credentials_event(
        self,
        plugin_id: str,
        *,
        action: Literal["updated", "generated", "deleted"],
        fields: list[str],
        status_dict: dict[str, Any],
    ) -> None:
        if self.context._events is None:
            return
        await self.context.events.emit(
            "after_plugin_credentials_update",
            payload={
                "plugin_name": plugin_id,
                "action": action,
                "fields": sorted(fields),
                "status": status_dict["status"],
                "configured": status_dict["configured"],
            },
            public=True,
        )

    async def list_plugins(self) -> list[dict[str, Any]]:
        """List all plugins declaring ``credentials_model`` with readiness summaries."""
        models = dict(self._models_provider())
        items: list[dict[str, Any]] = []
        for plugin_id in sorted(models):
            model = models[plugin_id]
            if not model.model_fields:
                continue
            stored, updated_at = await run_in_thread(
                self._read_stored_sync, self.context.config_dir, plugin_id, model
            )
            evaluated = evaluate_credentials_status(
                plugin_id, model, stored, updated_at, include_schema=False
            )
            items.append(
                {
                    "plugin_id": plugin_id,
                    "status": evaluated["status"],
                    "configured": evaluated["configured"],
                    "fields": evaluated["fields"],
                    "updated_at": evaluated["updated_at"],
                }
            )
        return items

    async def get_status(
        self, plugin_id: str, *, include_schema: bool = True
    ) -> dict[str, Any]:
        """Return readiness status, per-field metadata, and sanitized schema."""
        model = self._require_model(plugin_id)
        stored, updated_at = await run_in_thread(
            self._read_stored_sync, self.context.config_dir, plugin_id, model
        )
        return evaluate_credentials_status(
            plugin_id, model, stored, updated_at, include_schema=include_schema
        )

    async def load_validated(self, plugin_id: str) -> BaseModel | None:
        """Load and validate a plugin's ``credentials_model`` instance for runtime use."""
        model = self._require_model(plugin_id)
        stored, _ = await run_in_thread(
            self._read_stored_sync, self.context.config_dir, plugin_id, model
        )
        validation_payload = _normalize_for_validation(model, stored)
        try:
            return model.model_validate_json(
                json.dumps(validation_payload),
                strict=True,
                context={"plugin_name": plugin_id},
            )
        except ValidationError:
            return None

    async def update(
        self,
        plugin_id: str,
        values: dict[str, Any],
        *,
        replace: bool = False,
    ) -> dict[str, Any]:
        """Validate and atomically write or replace a plugin's managed credentials."""
        if not isinstance(values, dict):
            raise UserInputError("Plugin credentials must contain an object.")

        async with self._lifecycle_lock():
            async with self._plugin_lock(plugin_id):
                model = self._require_model(plugin_id)
                accepted_to_canonical, canonical_to_schema = _field_lookup_maps(model)

                unknown_fields = sorted(
                    key for key in values if key not in accepted_to_canonical
                )
                if unknown_fields:
                    raise UserInputError(
                        f"Unknown credential field(s) for plugin '{plugin_id}': {', '.join(unknown_fields)}."
                    )

                existing: dict[str, Any] = {}
                if not replace:
                    existing, _ = await run_in_thread(
                        self._read_stored_sync,
                        self.context.config_dir,
                        plugin_id,
                        model,
                    )

                candidate = dict(existing)
                changed_schema_fields: set[str] = set()
                for raw_key, val in values.items():
                    canonical = accepted_to_canonical[raw_key]
                    changed_schema_fields.add(canonical_to_schema[canonical])
                    if val is None or val == "":
                        candidate.pop(canonical, None)
                    else:
                        candidate[canonical] = val

                validation_payload = _normalize_for_validation(model, candidate)
                try:
                    validated = model.model_validate_json(
                        json.dumps(validation_payload),
                        strict=True,
                        context={"plugin_name": plugin_id},
                    )
                except ValidationError as error:
                    bad_fields = ", ".join(
                        ".".join(str(part) for part in item["loc"]) or "credentials"
                        for item in error.errors(
                            include_input=False, include_context=False
                        )[:10]
                    )
                    raise UserInputError(
                        f"Invalid credentials for plugin '{plugin_id}'. Check: {bad_fields}."
                    ) from None

                serialized = cast(
                    dict[str, Any], serialize_credentials_value(validated)
                )
                persisted = {
                    k: v
                    for k, v in serialized.items()
                    if k in candidate and _is_value_set(v)
                }

                from ..plugins.files import write_plugin_content

                await run_in_thread(
                    write_plugin_content,
                    self.context.config_dir,
                    plugin_id,
                    MANAGED_CREDENTIALS_FILENAME,
                    persisted,
                    scope="credentials",
                    format="json",
                )
                stored, updated_at = await run_in_thread(
                    self._read_stored_sync, self.context.config_dir, plugin_id, model
                )
                status_dict = evaluate_credentials_status(
                    plugin_id, model, stored, updated_at, include_schema=False
                )

        await self._emit_credentials_event(
            plugin_id,
            action="updated",
            fields=list(changed_schema_fields),
            status_dict=status_dict,
        )
        return status_dict

    async def generate(
        self,
        plugin_id: str,
        *,
        fields: list[str] | None = None,
        force: bool = False,
        only_auto_init: bool = False,
        return_all_generated: bool = False,
    ) -> tuple[list[str], dict[str, str], dict[str, Any]]:
        """Generate unset or regenerate declarative secret fields and persist atomically.

        Returns ``(generated_schema_fields, revealed_values, status_dict)``.
        """
        async with self._lifecycle_lock():
            async with self._plugin_lock(plugin_id):
                model = self._require_model(plugin_id)
                accepted_to_canonical, canonical_to_schema = _field_lookup_maps(model)

                specs: dict[str, GeneratedSecret] = {}
                for field_name, field_info in model.model_fields.items():
                    spec = extract_generated_secret_spec(field_info)
                    if spec is not None:
                        specs[field_name] = spec

                if fields is not None:
                    target_canonicals: list[str] = []
                    for raw_key in fields:
                        canonical = accepted_to_canonical.get(raw_key)
                        if canonical is None:
                            raise UserInputError(
                                f"Unknown credential field '{raw_key}' for plugin '{plugin_id}'."
                            )
                        if canonical not in specs:
                            raise UserInputError(
                                f"Credential field '{raw_key}' for plugin '{plugin_id}' is not declared as generatable."
                            )
                        if canonical not in target_canonicals:
                            target_canonicals.append(canonical)
                else:
                    target_canonicals = [
                        name
                        for name, spec in specs.items()
                        if not only_auto_init or spec.auto_init
                    ]

                existing, updated_at = await run_in_thread(
                    self._read_stored_sync, self.context.config_dir, plugin_id, model
                )
                candidate = dict(existing)
                generated_schema_fields: list[str] = []
                revealed: dict[str, str] = {}

                for canonical in target_canonicals:
                    already_set = canonical in existing and _is_value_set(
                        existing[canonical]
                    )
                    if already_set and not force:
                        continue
                    spec = specs[canonical]
                    new_value = spec.generate()
                    candidate[canonical] = new_value
                    schema_name = canonical_to_schema[canonical]
                    generated_schema_fields.append(schema_name)
                    if return_all_generated or spec.reveal_once:
                        revealed[schema_name] = new_value

                if generated_schema_fields:
                    from ..plugins.files import write_plugin_content

                    await run_in_thread(
                        write_plugin_content,
                        self.context.config_dir,
                        plugin_id,
                        MANAGED_CREDENTIALS_FILENAME,
                        candidate,
                        scope="credentials",
                        format="json",
                    )
                    stored, updated_at = await run_in_thread(
                        self._read_stored_sync,
                        self.context.config_dir,
                        plugin_id,
                        model,
                    )
                else:
                    stored = existing

                status_dict = evaluate_credentials_status(
                    plugin_id, model, stored, updated_at, include_schema=False
                )

        if generated_schema_fields:
            await self._emit_credentials_event(
                plugin_id,
                action="generated",
                fields=generated_schema_fields,
                status_dict=status_dict,
            )
        return generated_schema_fields, revealed, status_dict

    async def delete(
        self, plugin_id: str, *, field: str | None = None
    ) -> tuple[bool, dict[str, Any]]:
        """Delete all managed credentials or a single field for a plugin."""
        async with self._lifecycle_lock():
            async with self._plugin_lock(plugin_id):
                model = self._require_model(plugin_id)
                accepted_to_canonical, canonical_to_schema = _field_lookup_maps(model)

                canonical_target: str | None = None
                if field is not None:
                    canonical_target = accepted_to_canonical.get(field)
                    if canonical_target is None:
                        raise UserInputError(
                            f"Unknown credential field '{field}' for plugin '{plugin_id}'."
                        )

                from ..plugins.files import delete_plugin_file, write_plugin_content

                changed_fields: list[str] = []
                if canonical_target is None:
                    deleted = await run_in_thread(
                        delete_plugin_file,
                        self.context.config_dir,
                        plugin_id,
                        MANAGED_CREDENTIALS_FILENAME,
                        scope="credentials",
                        missing_ok=True,
                    )
                    if deleted:
                        changed_fields = list(canonical_to_schema.values())
                else:
                    existing, _ = await run_in_thread(
                        self._read_stored_sync,
                        self.context.config_dir,
                        plugin_id,
                        model,
                    )
                    if canonical_target not in existing:
                        deleted = False
                    else:
                        existing.pop(canonical_target, None)
                        deleted = True
                        changed_fields = [canonical_to_schema[canonical_target]]
                        if not existing:
                            await run_in_thread(
                                delete_plugin_file,
                                self.context.config_dir,
                                plugin_id,
                                MANAGED_CREDENTIALS_FILENAME,
                                scope="credentials",
                                missing_ok=True,
                            )
                        else:
                            await run_in_thread(
                                write_plugin_content,
                                self.context.config_dir,
                                plugin_id,
                                MANAGED_CREDENTIALS_FILENAME,
                                existing,
                                scope="credentials",
                                format="json",
                            )

                stored, updated_at = await run_in_thread(
                    self._read_stored_sync, self.context.config_dir, plugin_id, model
                )
                status_dict = evaluate_credentials_status(
                    plugin_id, model, stored, updated_at, include_schema=False
                )

        if deleted:
            await self._emit_credentials_event(
                plugin_id,
                action="deleted",
                fields=changed_fields,
                status_dict=status_dict,
            )
        return deleted, status_dict
