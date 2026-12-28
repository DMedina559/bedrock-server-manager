"""Plugin static-mount containment and FastAPI router validation helpers."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ...credentials.storage import CREDENTIALS_DIR_NAME
from ..sdk.version import PLUGIN_EXT_API_PREFIX
from .files import plugin_path
from .protocols import PluginRouteValidator

logger = logging.getLogger(__name__)

_FORBIDDEN_PLUGIN_ROUTE_PREFIXES = (
    "/api",
    "/auth",
    "/audit-log",
    "/ws",
    "/docs",
    "/app",
)


def plugin_ext_prefix(plugin_id: str) -> str:
    """Return the core-managed HTTP prefix for ``plugin_id``'s custom routes."""
    return f"{PLUGIN_EXT_API_PREFIX}/{plugin_id}"


def _is_forbidden_plugin_path(path: str) -> bool:
    return any(
        path == prefix or path.startswith(prefix + "/")
        for prefix in _FORBIDDEN_PLUGIN_ROUTE_PREFIXES
    )


def validate_plugin_router_prefixes(plugin_id: str, routers: Iterable[Any]) -> None:
    """Reject plugin routers that declare absolute core prefixes or unsafe path segments."""
    mount_prefix = plugin_ext_prefix(plugin_id)
    for router in routers:
        prefix = str(getattr(router, "prefix", "") or "")
        if (
            any(c in prefix for c in "\\?#")
            or any(ord(c) <= 32 or ord(c) == 127 for c in prefix)
            or ".." in prefix.split("/")
        ):
            raise ValueError(
                f"Plugin '{plugin_id}' router prefix '{prefix}' contains invalid path characters."
            )
        if prefix and _is_forbidden_plugin_path(prefix):
            raise ValueError(
                f"Plugin '{plugin_id}' router must not declare absolute prefix '{prefix}'; "
                f"core mounts plugin routes automatically under '{mount_prefix}'."
            )
        for route in getattr(router, "routes", ()):
            route_path = str(getattr(route, "path", "") or "")
            if any(c in route_path for c in "\\?#") or ".." in route_path.split("/"):
                raise ValueError(
                    f"Plugin '{plugin_id}' route '{route_path}' contains invalid path characters."
                )
            if route_path and _is_forbidden_plugin_path(route_path):
                raise ValueError(
                    f"Plugin '{plugin_id}' route '{route_path}' must be relative; "
                    f"core mounts plugin routes automatically under '{mount_prefix}'."
                )


def validate_static_mounts(
    plugin_name: str,
    mounts: list[Any],
    *,
    plugin_dirs: Iterable[Path],
    config_dir: str | None = None,
    warn_invalid: bool = False,
) -> list[tuple[str, Path, str]]:
    """Validate plugin static mounts against allowed roots, symlinks, and prefixes."""
    allowed_roots: list[Path] = []
    for p_dir in plugin_dirs:
        try:
            p_root = p_dir.resolve()
            pkg_dir = (p_root / plugin_name).resolve()
            if pkg_dir.is_relative_to(p_root):
                allowed_roots.append(pkg_dir)
        except ValueError:
            continue

    credentials_root: Path | None = None
    if config_dir:
        credentials_root = (Path(config_dir) / CREDENTIALS_DIR_NAME).resolve()
        for scope in ("private", "public"):
            try:
                data_root = plugin_path(config_dir, plugin_name, scope=scope).resolve()
                allowed_roots.append(data_root)
            except Exception:
                continue

    allowed_prefixes = (f"/plugins/{plugin_name}", f"/{plugin_name}")
    valid_mounts: list[tuple[str, Path, str]] = []
    for m in mounts:
        if isinstance(m, tuple) and len(m) == 3:
            route_path, static_dir, mount_name = m
            if (
                not isinstance(route_path, str)
                or not isinstance(mount_name, str)
                or not mount_name.strip()
                or not any(
                    route_path == pfx or route_path.startswith(pfx + "/")
                    for pfx in allowed_prefixes
                )
                or any(c in route_path for c in "\\?#")
                or any(ord(c) <= 32 or ord(c) == 127 for c in route_path)
                or ".." in route_path.split("/")
            ):
                if warn_invalid:
                    logger.warning(
                        "Plugin '%s' provided invalid static mount route '%s'",
                        plugin_name,
                        route_path,
                    )
                continue
            candidate = Path(static_dir)
            if candidate.is_symlink():
                if warn_invalid:
                    logger.warning(
                        "Plugin '%s' provided symlink static mount path: '%s'",
                        plugin_name,
                        static_dir,
                    )
                continue
            resolved_dir = candidate.resolve()
            if credentials_root is not None:
                try:
                    if resolved_dir.is_relative_to(credentials_root):
                        if warn_invalid:
                            logger.warning(
                                "Plugin '%s' attempted to mount restricted credentials directory: '%s'",
                                plugin_name,
                                static_dir,
                            )
                        continue
                except ValueError:
                    pass
            is_safe = False
            for allowed_root in allowed_roots:
                try:
                    if resolved_dir.is_relative_to(allowed_root):
                        is_safe = True
                        break
                except ValueError:
                    continue
            if is_safe and resolved_dir.is_dir():
                valid_mounts.append((route_path, resolved_dir, mount_name))
            elif warn_invalid:
                logger.warning(
                    "Plugin '%s' provided invalid or out-of-bounds static mount path: '%s'",
                    plugin_name,
                    static_dir,
                )
    return valid_mounts


def validate_web_routers(
    web_app: Any,
    mounted_routes: dict[str, list[Any]],
    owner_routers: Mapping[str, list[Any]],
    access_policy: Any,
    *,
    extra_owner: str | None = None,
    extra: Iterable[Any] = (),
    validator: PluginRouteValidator | None = None,
) -> None:
    """Validate plugin FastAPI routers under their core-managed prefixes."""
    if validator is None:
        from ...web.router_validation import validate_plugin_routes

        validator = validate_plugin_routes

    prefixed_routers: list[tuple[str, Any]] = []
    for owner, routers in owner_routers.items():
        validate_plugin_router_prefixes(owner, routers)
        mount_prefix = plugin_ext_prefix(owner)
        for router in routers:
            prefixed_routers.append((mount_prefix, router))

    extra_list = list(extra)
    if extra_list:
        if not extra_owner:
            raise ValueError(
                "extra_owner is required when validating extra plugin routers"
            )
        validate_plugin_router_prefixes(extra_owner, extra_list)
        extra_prefix = plugin_ext_prefix(extra_owner)
        for router in extra_list:
            prefixed_routers.append((extra_prefix, router))

    mounted = {id(route) for routes in mounted_routes.values() for route in routes}
    base = (
        [route for route in web_app.routes if id(route) not in mounted]
        if web_app
        else []
    )
    validator(base, prefixed_routers, access_policy)
