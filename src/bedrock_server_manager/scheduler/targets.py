"""Target schemas, resource adapters, and target adapter registry for the scheduler."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from collections.abc import Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from ..error import UserInputError
from ..foundation.concurrency import run_in_thread

logger = logging.getLogger(__name__)

_ADAPTER_TIMEOUT_SECONDS = 30.0
_RESOURCE_TYPE_RE = re.compile(r"^[a-zA-Z0-9_.-]+(?::[a-zA-Z0-9_.-]+)?$")


class TargetOption(BaseModel):
    """Selectable resource item returned by a target adapter enumerator."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    description: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class TargetAdapterProtocol(Protocol):
    """Contract for enumerating and resolving a scheduler target resource type."""

    resource_type: str
    label: str
    description: str
    owner: str
    generation: int

    async def enumerate(self, context: Any) -> list[TargetOption]: ...

    async def resolve(self, context: Any, target_id: str) -> Any: ...


def resource_ids_field(
    resource_type: str,
    *,
    title: str | None = None,
    description: str = "",
) -> Any:
    """Create a Pydantic field for an explicit non-empty list of resource IDs."""
    extra: dict[str, Any] = {"x-bsm-resource": resource_type}
    return Field(
        ...,
        min_length=1,
        title=title,
        description=description,
        json_schema_extra=extra,
    )


class TargetModel(BaseModel):
    """Base Pydantic model for task-defined explicit target selections."""

    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="after")
    def _validate_resource_lists(self) -> TargetModel:
        for field_name in type(self).model_fields:
            value = getattr(self, field_name)
            if isinstance(value, list):
                deduped: list[str] = []
                seen: set[str] = set()
                for item in value:
                    if not isinstance(item, str) or not item.strip():
                        raise ValueError(
                            f"Target list '{field_name}' must contain non-empty string IDs"
                        )
                    if item not in seen:
                        seen.add(item)
                        deduped.append(item)
                if not deduped:
                    raise ValueError(f"Target list '{field_name}' must not be empty")
                object.__setattr__(self, field_name, deduped)
        return self


class ServerTargetModel(TargetModel):
    """Explicit selection of one or more Bedrock servers."""

    servers: list[str] = resource_ids_field(
        "servers",
        title="Servers",
        description="Explicit list of Bedrock server names to target.",
    )


class PlayerTargetModel(TargetModel):
    """Explicit selection of one or more known players."""

    players: list[str] = resource_ids_field(
        "players",
        title="Players",
        description="Explicit list of known player IDs, XUIDs, or names to target.",
    )


class ServerPlayerTargetModel(TargetModel):
    """Composite target selection pairing servers with players."""

    servers: list[str] = resource_ids_field(
        "servers",
        title="Servers",
        description="Explicit list of Bedrock server names to target.",
    )
    players: list[str] = resource_ids_field(
        "players",
        title="Players",
        description="Explicit list of known players to target on each selected server.",
    )


class MarketplaceSourceTargetModel(TargetModel):
    """Explicit selection of one or more BSM Marketplace sources."""

    sources: list[str] = resource_ids_field(
        "marketplace_sources",
        title="Marketplace Sources",
        description="Explicit list of BSM Marketplace source IDs to target.",
    )


class BackupDestinationTargetModel(TargetModel):
    """Explicit selection of one or more configured backup destinations."""

    destinations: list[str] = resource_ids_field(
        "backup_destinations",
        title="Backup Destinations",
        description="Explicit list of configured backup destination names to target.",
    )


def extract_target_resources(
    target_model: type[BaseModel] | None,
) -> dict[str, str]:
    """Return ``{field_name: resource_type}`` for fields carrying ``x-bsm-resource``."""
    if target_model is None:
        return {}
    resources: dict[str, str] = {}
    for field_name, field_info in target_model.model_fields.items():
        extra = field_info.json_schema_extra
        if isinstance(extra, dict):
            resource_type = extra.get("x-bsm-resource")
            if isinstance(resource_type, str) and resource_type:
                resources[field_name] = resource_type
    return resources


def _coerce_option(raw: Any) -> TargetOption:
    if isinstance(raw, TargetOption):
        return raw
    if isinstance(raw, str):
        return TargetOption(id=raw, label=raw)
    if isinstance(raw, dict):
        return TargetOption.model_validate(raw)
    raise TypeError(f"Unsupported target option value: {type(raw).__name__}")


@dataclass(frozen=True)
class TargetAdapter:
    """Concrete target adapter backed by sync or async enumerator/resolver callables."""

    resource_type: str
    enumerate_fn: Callable[..., Any]
    resolve_fn: Callable[..., Any] | None = None
    lock_provider: Callable[..., AbstractAsyncContextManager[Any]] | None = None
    contention_check: Callable[..., bool] | None = None
    label: str = ""
    description: str = ""
    owner: str = "application"
    generation: int = 0

    async def enumerate(self, context: Any) -> list[TargetOption]:
        """Enumerate available resource options for this adapter."""
        raw = await self._invoke(self.enumerate_fn, context)
        if inspect.isawaitable(raw):
            raw = await raw
        if raw is None:
            return []
        return [_coerce_option(item) for item in raw]

    async def resolve(self, context: Any, target_id: str) -> Any:
        """Resolve a single target identifier to its runtime object or option."""
        if self.resolve_fn is not None:
            result = await self._invoke(self.resolve_fn, context, target_id)
            if inspect.isawaitable(result):
                result = await result
            return result
        options = await self.enumerate(context)
        for option in options:
            if option.id == target_id:
                return option
        raise LookupError(
            f"Target '{target_id}' was not found for resource '{self.resource_type}'"
        )

    async def _invoke(self, func: Callable[..., Any], *args: Any) -> Any:
        if self.owner.startswith("plugin:") and not inspect.iscoroutinefunction(func):
            return await run_in_thread(_invoke_adapter_callable, func, *args)
        return _invoke_adapter_callable(func, *args)


def _invoke_adapter_callable(
    func: Callable[..., Any],
    context: Any,
    *args: Any,
) -> Any:
    """Call an adapter function, injecting ``context`` only if accepted."""
    try:
        sig = inspect.signature(func)
        params = list(sig.parameters.values())
    except (ValueError, TypeError):
        return func(context, *args)

    positional = [
        p
        for p in params
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    expected_without_context = len(args)
    if not has_varargs and len(positional) == expected_without_context:
        return func(*args)
    return func(context, *args)


class TargetAdapterRegistry:
    """Registry of built-in and plugin-provided scheduler target adapters."""

    def __init__(self, context: Any = None):
        self.context = context
        self._adapters: dict[str, TargetAdapter] = {}

    @property
    def adapters(self) -> dict[str, TargetAdapter]:
        """Return the mapping of registered adapters."""
        return self._adapters

    def get(self, resource_type: str) -> TargetAdapter | None:
        """Return the active adapter for ``resource_type`` if available."""
        adapter = self._adapters.get(resource_type)
        if adapter is None:
            return None
        if adapter.owner != "application" and self.context is not None:
            try:
                self.context.events.check_owner(adapter.owner, adapter.generation)
            except RuntimeError:
                self._adapters.pop(resource_type, None)
                return None
        return adapter

    def available(self, resource_type: str) -> bool:
        """Return whether an active adapter is registered for ``resource_type``."""
        return self.get(resource_type) is not None

    def remove_owner(self, owner: str) -> None:
        """Remove all target adapters owned by ``owner``."""
        for key, adapter in list(self._adapters.items()):
            if adapter.owner == owner:
                self._adapters.pop(key, None)

    def register(
        self,
        resource_type: str,
        enumerate_fn: Callable[..., Any],
        *,
        resolve_fn: Callable[..., Any] | None = None,
        lock_provider: Callable[..., AbstractAsyncContextManager[Any]] | None = None,
        contention_check: Callable[..., bool] | None = None,
        label: str = "",
        description: str = "",
        owner: str = "application",
        generation: int = 0,
    ) -> TargetAdapter:
        """Register a resource target adapter in the registry."""
        if not callable(enumerate_fn):
            raise TypeError("Target adapter enumerator must be callable")
        if resolve_fn is not None and not callable(resolve_fn):
            raise TypeError("Target adapter resolver must be callable")

        if owner.startswith("plugin:"):
            plugin_prefix = owner.removeprefix("plugin:")
            if ":" not in resource_type and re.fullmatch(
                r"[a-zA-Z0-9_.-]+", resource_type
            ):
                resource_type = f"{plugin_prefix}:{resource_type}"
            if not resource_type.startswith(plugin_prefix + ":"):
                raise ValueError(
                    "Plugin target adapter resource types must use the plugin namespace"
                )

        if not _RESOURCE_TYPE_RE.fullmatch(resource_type) or len(resource_type) > 160:
            raise ValueError(
                "Target adapter resource_type must match '[namespace:]name' within 160 chars"
            )
        if resource_type in self._adapters and self.available(resource_type):
            if owner != "application":
                raise ValueError(
                    f"Target adapter '{resource_type}' is already registered"
                )

        adapter = TargetAdapter(
            resource_type=resource_type,
            enumerate_fn=enumerate_fn,
            resolve_fn=resolve_fn,
            lock_provider=lock_provider,
            contention_check=contention_check,
            label=label or resource_type.replace("_", " ").replace(":", " / ").title(),
            description=description,
            owner=owner,
            generation=generation,
        )
        self._adapters[resource_type] = adapter
        return adapter

    def list_metadata(self) -> dict[str, dict[str, JsonValue]]:
        """Return serializable metadata for all active target adapters."""
        result: dict[str, dict[str, JsonValue]] = {}
        for key in sorted(list(self._adapters)):
            adapter = self.get(key)
            if adapter is None:
                continue
            result[key] = {
                "resource_type": adapter.resource_type,
                "label": adapter.label,
                "description": adapter.description,
                "owner": adapter.owner,
            }
        return result

    async def enumerate(self, resource_type: str) -> list[TargetOption]:
        """Enumerate options from the registered adapter for ``resource_type``."""
        adapter = self.get(resource_type)
        if adapter is None:
            raise UserInputError(f"Unknown target resource type '{resource_type}'")
        return cast(
            list[TargetOption],
            await self._run_owned(adapter, adapter.enumerate, self.context),
        )

    async def resolve(self, resource_type: str, target_id: str) -> Any:
        """Resolve ``target_id`` via the registered adapter for ``resource_type``."""
        adapter = self.get(resource_type)
        if adapter is None:
            raise LookupError(f"Target adapter '{resource_type}' is unavailable")
        return await self._run_owned(adapter, adapter.resolve, self.context, target_id)

    async def _run_owned(
        self, adapter: TargetAdapter, call: Callable[..., Any], *args: Any
    ) -> Any:
        manager = getattr(self.context, "_plugin_manager", None)
        plugin_name = adapter.owner.removeprefix("plugin:")
        if (
            manager is not None
            and adapter.owner.startswith("plugin:")
            and not manager.accepts_owned_work(plugin_name)
        ):
            raise RuntimeError("Target adapter owner is unloading")
        tasks = (
            manager.plugin_tasks.setdefault(plugin_name, [])
            if manager is not None and adapter.owner.startswith("plugin:")
            else []
        )
        task = asyncio.create_task(
            call(*args), name=f"target-adapter:{adapter.resource_type}"
        )
        tasks.append(task)

        def done(future: asyncio.Task[Any]) -> None:
            if future in tasks:
                tasks.remove(future)
            if not future.cancelled():
                future.exception()

        task.add_done_callback(done)
        try:
            completed, _ = await asyncio.wait({task}, timeout=_ADAPTER_TIMEOUT_SECONDS)
            if not completed:
                raise TimeoutError(
                    f"Target adapter '{adapter.resource_type}' timed out"
                )
            result = task.result()
            if self.get(adapter.resource_type) is not adapter:
                raise RuntimeError("Target adapter is no longer active")
            if (
                manager is not None
                and adapter.owner.startswith("plugin:")
                and not manager.accepts_owned_work(plugin_name)
            ):
                raise RuntimeError("Target adapter owner is unloading")
            return result
        except BaseException:
            if not task.done():
                task.cancel()
                try:
                    await asyncio.wait({task}, timeout=2.0)
                except BaseException:
                    pass
            raise


def register_builtin_target_adapters(
    registry: TargetAdapterRegistry,
    *,
    server_enumerator: Callable[[], Iterable[str]] | None = None,
    server_resolver: Callable[[str], Any] | None = None,
    server_lock_provider: (
        Callable[[str], AbstractAsyncContextManager[Any]] | None
    ) = None,
    server_contention_check: Callable[[str], bool] | None = None,
) -> None:
    """Register core built-in target adapters for servers, players, marketplace, and backups."""

    def _enumerate_servers(context: Any) -> list[TargetOption]:
        if server_enumerator is not None:
            names = sorted(set(server_enumerator()))
        elif context is not None and getattr(context, "state", None) is not None:
            names = sorted(set(context.state.servers.servers))
        else:
            names = []
        return [TargetOption(id=name, label=name) for name in names]

    def _resolve_server(context: Any, target_id: str) -> Any:
        if server_resolver is not None:
            return server_resolver(target_id)
        if context is None:
            raise LookupError(
                f"Server '{target_id}' cannot be resolved without context"
            )
        known = (
            set(server_enumerator())
            if server_enumerator is not None
            else set(context.state.servers.servers)
        )
        if target_id not in known:
            raise LookupError(f"Server '{target_id}' not found")
        return context.get_server(target_id, require_installation=False)

    def _server_lock(context: Any, target_id: str) -> AbstractAsyncContextManager[Any]:
        if server_lock_provider is not None:
            return server_lock_provider(target_id)
        server = _resolve_server(context, target_id)
        if hasattr(server, "operation_lock"):
            return cast(AbstractAsyncContextManager[Any], server.operation_lock)
        raise RuntimeError(
            f"Target server '{target_id}' does not provide an operation lock."
        )

    def _server_contention(context: Any, target_id: str) -> bool:
        if server_contention_check is not None:
            return bool(server_contention_check(target_id))
        try:
            server = _resolve_server(context, target_id)
        except Exception:
            return False
        lock = getattr(server, "operation_lock", None)
        if lock is None:
            return False
        return bool(lock.locked() or getattr(lock, "waiting", False))

    registry.register(
        "servers",
        _enumerate_servers,
        resolve_fn=_resolve_server,
        lock_provider=_server_lock,
        contention_check=_server_contention,
        label="Servers",
        description="Managed Bedrock server instances.",
        owner="application",
    )

    async def _enumerate_players(context: Any) -> list[TargetOption]:
        if context is None or getattr(context, "storage", None) is None:
            return []
        rows = await context.storage.get_all_players()
        options: list[TargetOption] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            player_id = row.get("xuid") or row.get("name") or row.get("id")
            if player_id is None or not str(player_id).strip():
                continue
            name = str(row.get("name") or player_id)
            xuid = row.get("xuid")
            options.append(
                TargetOption(
                    id=str(player_id),
                    label=name,
                    description=f"XUID: {xuid}" if xuid else None,
                    metadata={
                        "name": name,
                        "xuid": str(xuid) if xuid is not None else None,
                        "id": row.get("id"),
                    },
                )
            )
        options.sort(key=lambda item: (item.label.lower(), item.id))
        return options

    async def _resolve_player(context: Any, target_id: str) -> dict[str, Any]:
        if context is None or getattr(context, "storage", None) is None:
            raise LookupError(f"Player '{target_id}' cannot be resolved")
        rows = await context.storage.get_all_players()
        for row in rows:
            if not isinstance(row, dict):
                continue
            candidates = {
                str(v)
                for v in (row.get("xuid"), row.get("name"), row.get("id"))
                if v is not None
            }
            if target_id in candidates:
                return dict(row)
        # Fallback: allow resolving players that exist on ban lists even if not in players table.
        from sqlalchemy import func, or_, select

        from ..db.models import ServerBan

        async with context.storage.transaction() as session:
            ban_res = await session.execute(
                select(ServerBan)
                .where(
                    or_(
                        ServerBan.xuid == target_id,
                        func.lower(ServerBan.player_name) == target_id.lower(),
                    )
                )
                .limit(1)
            )
            ban_row = ban_res.scalar_one_or_none()
            if ban_row is not None:
                return {
                    "id": None,
                    "name": str(ban_row.player_name or target_id),
                    "xuid": str(ban_row.xuid) if ban_row.xuid else None,
                }
        raise LookupError(f"Player '{target_id}' not found")

    registry.register(
        "players",
        _enumerate_players,
        resolve_fn=_resolve_player,
        label="Players",
        description="Known players tracked in the BSM player database.",
        owner="application",
    )

    async def _enumerate_player_groups(context: Any) -> list[TargetOption]:
        if context is None or getattr(context, "storage", None) is None:
            return []
        groups = await context.storage.list_player_groups()
        options: list[TargetOption] = []
        for g in groups:
            if not isinstance(g, dict) or g.get("id") is None:
                continue
            gid = str(g["id"])
            name = str(g.get("name") or gid)
            count = int(g.get("member_count") or 0)
            options.append(
                TargetOption(
                    id=gid,
                    label=f"{name} ({count} member{'s' if count != 1 else ''})",
                    metadata={
                        "id": g["id"],
                        "name": name,
                        "color": g.get("color"),
                        "member_count": count,
                    },
                )
            )
        options.sort(key=lambda item: (item.label.lower(), item.id))
        return options

    async def _resolve_player_group(context: Any, target_id: str) -> dict[str, Any]:
        if context is None or getattr(context, "storage", None) is None:
            raise LookupError(f"Player group '{target_id}' cannot be resolved")
        groups = await context.storage.list_player_groups()
        for g in groups:
            if (
                str(g.get("id")) == target_id
                or str(g.get("name", "")).lower() == target_id.lower()
            ):
                return dict(g)
        raise LookupError(f"Player group '{target_id}' not found")

    registry.register(
        "player_groups",
        _enumerate_player_groups,
        resolve_fn=_resolve_player_group,
        label="Player Groups",
        description="Managed player groups tracked in the BSM player database.",
        owner="application",
    )

    async def _enumerate_marketplace_sources(context: Any) -> list[TargetOption]:
        if context is None or getattr(context, "marketplace", None) is None:
            return []
        sources = await context.marketplace.list_sources()
        options: list[TargetOption] = []
        for src in sources:
            if not isinstance(src, dict):
                continue
            src_id = str(src.get("id") or src.get("name") or "").strip()
            if not src_id:
                continue
            options.append(
                TargetOption(
                    id=src_id,
                    label=str(src.get("name") or src_id),
                    description=src.get("location") or src.get("url"),
                    metadata={"enabled": bool(src.get("enabled", True))},
                )
            )
        options.sort(key=lambda item: (item.label.lower(), item.id))
        return options

    async def _resolve_marketplace_source(
        context: Any, target_id: str
    ) -> dict[str, Any]:
        if context is None or getattr(context, "marketplace", None) is None:
            raise LookupError(f"Marketplace source '{target_id}' cannot be resolved")
        sources = await context.marketplace.list_sources()
        for src in sources:
            if isinstance(src, dict) and target_id in {
                str(src.get("id", "")),
                str(src.get("name", "")),
            }:
                return dict(src)
        raise LookupError(f"Marketplace source '{target_id}' not found")

    registry.register(
        "marketplace_sources",
        _enumerate_marketplace_sources,
        resolve_fn=_resolve_marketplace_source,
        label="Marketplace Sources",
        description="Configured BSM Marketplace catalog sources.",
        owner="application",
    )

    def _enumerate_backup_destinations(context: Any) -> list[TargetOption]:
        if context is None or getattr(context, "settings", None) is None:
            return []
        raw = context.settings.get("backups.destinations", {}) or {}
        if not isinstance(raw, dict):
            return []
        options: list[TargetOption] = []
        for name, dest in sorted(raw.items()):
            path = (
                dest.get("path")
                if isinstance(dest, dict)
                else getattr(dest, "path", None)
            )
            enabled = (
                bool(dest.get("enabled", True))
                if isinstance(dest, dict)
                else bool(getattr(dest, "enabled", True))
            )
            options.append(
                TargetOption(
                    id=str(name),
                    label=str(name),
                    description=str(path) if path else None,
                    metadata={"enabled": enabled, "path": str(path) if path else None},
                )
            )
        return options

    def _resolve_backup_destination(context: Any, target_id: str) -> dict[str, Any]:
        if context is None or getattr(context, "settings", None) is None:
            raise LookupError(f"Backup destination '{target_id}' cannot be resolved")
        raw = context.settings.get("backups.destinations", {}) or {}
        if not isinstance(raw, dict) or target_id not in raw:
            raise LookupError(f"Backup destination '{target_id}' not found")
        dest = raw[target_id]
        if isinstance(dest, dict):
            return {"name": target_id, **dest}
        if hasattr(dest, "model_dump"):
            return {"name": target_id, **dest.model_dump()}
        return {"name": target_id, "value": dest}

    registry.register(
        "backup_destinations",
        _enumerate_backup_destinations,
        resolve_fn=_resolve_backup_destination,
        label="Backup Destinations",
        description="Configured external or secondary backup storage destinations.",
        owner="application",
    )
