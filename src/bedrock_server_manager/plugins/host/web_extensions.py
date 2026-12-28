"""Plugin static-mount containment and FastAPI router validation helpers."""

from __future__ import annotations

import copy
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from starlette.routing import compile_path

from ...credentials.storage import CREDENTIALS_DIR_NAME
from ..sdk.version import PLUGIN_EXT_API_PREFIX, validate_plugin_route_path
from .files import plugin_path
from .protocols import PluginRouteValidator

logger = logging.getLogger(__name__)

_LEGACY_API_SLUG_RE = re.compile(r"^/api/([A-Za-z0-9][A-Za-z0-9_-]*)(/.*)?$")
_VERSION_SLUG_RE = re.compile(r"^v\d+$", re.IGNORECASE)
_RESERVED_LEGACY_API_SLUGS: frozenset[str] = frozenset(
    {
        "access",
        "account",
        "audit-log",
        "auth",
        "content",
        "diagnostics",
        "downloads",
        "events",
        "ext",
        "health",
        "info",
        "logs",
        "marketplace",
        "metrics",
        "openapi.json",
        "panorama",
        "players",
        "plugins",
        "register",
        "runtime",
        "scheduler",
        "server",
        "servers",
        "settings",
        "setup",
        "tasks",
        "themes",
        "users",
        "versions",
        "ws",
    }
)


def extract_core_api_roots(
    web_app: Any,
    mounted_routes: Mapping[str, list[Any]] | None = None,
) -> frozenset[str]:
    """Collect core-owned top-level ``/api/vN/<segment>`` roots to protect from legacy aliases."""
    roots = set(_RESERVED_LEGACY_API_SLUGS)
    if web_app is None:
        return frozenset(roots)
    mounted_ids = (
        {id(r) for routes in mounted_routes.values() for r in routes}
        if mounted_routes
        else set()
    )
    for route in getattr(web_app, "routes", ()):
        if id(route) in mounted_ids:
            continue
        path = str(getattr(route, "path", "") or "")
        match = re.match(r"^/api/(?:v\d+/)?([^/]+)", path)
        if match:
            roots.add(match.group(1).lower())
    return frozenset(roots)


def _check_safe_legacy_api_path(path: str, label: str) -> None:
    if (
        "//" in path
        or any(c in path for c in "\\?#")
        or any(ord(c) <= 32 or ord(c) == 127 for c in path)
    ):
        raise ValueError(f"Plugin {label} '{path}' contains invalid path characters.")
    decoded = unquote(path)
    if (
        "//" in decoded
        or any(c in decoded for c in "\\?#")
        or any(ord(c) <= 32 or ord(c) == 127 for c in decoded)
        or any(segment in (".", "..") for segment in decoded.split("/"))
    ):
        raise ValueError(
            f"Plugin {label} '{path}' contains unsafe path traversal or control characters."
        )


def _validate_legacy_api_slug(
    plugin_id: str,
    slug: str,
    *,
    core_api_roots: frozenset[str],
    existing_aliases: Mapping[str, str],
    mount_prefix: str,
) -> str:
    slug_lower = slug.lower()
    if slug_lower in core_api_roots or _VERSION_SLUG_RE.match(slug_lower):
        raise ValueError(
            f"Legacy plugin '{plugin_id}' cannot claim reserved core API prefix "
            f"'/api/{slug}'; use relative paths under '{mount_prefix}'."
        )
    legacy_prefix = f"/api/{slug}"
    for existing in existing_aliases:
        if existing.lower() == legacy_prefix.lower():
            raise ValueError(
                f"Legacy plugin '{plugin_id}' prefix '{legacy_prefix}' collides with "
                f"another plugin's legacy route alias."
            )
    return legacy_prefix


def _rebase_route_path(route: Any, strip_prefix: str) -> Any:
    copied = copy.copy(route)
    raw_path = str(getattr(copied, "path", "") or "")
    remainder = (
        raw_path[len(strip_prefix) :] if raw_path.startswith(strip_prefix) else raw_path
    )  # noqa: E203
    new_path = (
        remainder
        if remainder.startswith("/")
        else f"/{remainder}" if remainder else "/"
    )
    copied.path = new_path
    path_regex, path_format, param_convertors = compile_path(new_path)
    copied.path_regex = path_regex
    copied.path_format = path_format
    copied.param_convertors = param_convertors
    return copied


def normalize_legacy_plugin_routers(
    plugin_id: str,
    routers: Iterable[Any],
    *,
    core_api_roots: frozenset[str] = _RESERVED_LEGACY_API_SLUGS,
    existing_aliases: Mapping[str, str] | None = None,
    mount_base: str = PLUGIN_EXT_API_PREFIX,
) -> tuple[list[Any], dict[str, str]]:
    """Safely normalize historical ``/api/<slug>`` routers for legacy plugins.

    Only intended for legacy plugins omitting ``plugin_api_version``. Rewrites
    non-colliding ``/api/<slug>`` prefixes into relative routers mounted under
    ``/api/v1/ext/<plugin_id>`` and returns ``(normalized_routers, legacy_aliases)``.
    When a single plugin exposes multiple distinct ``/api/<slug>`` namespaces,
    each ``<slug>`` is preserved as a sub-namespace under
    ``/api/v1/ext/<plugin_id>/<slug>`` so distinct legacy namespaces do not
    collide or cross-expose routes.
    """
    router_list = list(routers)
    existing = dict(existing_aliases or {})
    target_v1_prefix = plugin_ext_prefix(plugin_id, mount_base=PLUGIN_EXT_API_PREFIX)
    mount_prefix = plugin_ext_prefix(plugin_id, mount_base=mount_base)

    # First pass: validate safety and collect all distinct /api/<slug> roots
    # declared by this plugin before rebasing any routes.
    distinct_slugs: list[str] = []
    seen_slugs: set[str] = set()

    def _record_slug(slug: str) -> None:
        if slug not in seen_slugs:
            _validate_legacy_api_slug(
                plugin_id,
                slug,
                core_api_roots=core_api_roots,
                existing_aliases=existing,
                mount_prefix=mount_prefix,
            )
            seen_slugs.add(slug)
            distinct_slugs.append(slug)

    for router in router_list:
        prefix = str(getattr(router, "prefix", "") or "")
        prefix_match = _LEGACY_API_SLUG_RE.match(prefix)
        if prefix_match is not None:
            _check_safe_legacy_api_path(prefix, f"'{plugin_id}' router prefix")
            _record_slug(prefix_match.group(1))
            for route in getattr(router, "routes", ()):
                route_path = str(getattr(route, "path", "") or "")
                _check_safe_legacy_api_path(route_path, f"'{plugin_id}' route")
            continue

        if not prefix:
            for route in getattr(router, "routes", ()):
                route_path = str(getattr(route, "path", "") or "")
                r_match = _LEGACY_API_SLUG_RE.match(route_path)
                if r_match is not None:
                    _check_safe_legacy_api_path(route_path, f"'{plugin_id}' route")
                    _record_slug(r_match.group(1))

    preserve_slug_namespace = len(distinct_slugs) > 1
    normalized: list[Any] = []
    aliases: dict[str, str] = {}

    for router in router_list:
        prefix = str(getattr(router, "prefix", "") or "")
        prefix_match = _LEGACY_API_SLUG_RE.match(prefix)
        if prefix_match is not None:
            slug = prefix_match.group(1)
            sub_prefix = prefix_match.group(2) or ""
            legacy_prefix = f"/api/{slug}"
            strip_prefix = "/api" if preserve_slug_namespace else legacy_prefix
            target_prefix = (
                f"{target_v1_prefix}/{slug}"
                if preserve_slug_namespace
                else target_v1_prefix
            )
            new_router = copy.copy(router)
            new_router.prefix = (
                f"/{slug}{sub_prefix}" if preserve_slug_namespace else sub_prefix
            )
            new_router.routes = [
                _rebase_route_path(route, strip_prefix)
                for route in getattr(router, "routes", ())
            ]
            normalized.append(new_router)
            aliases[legacy_prefix] = target_prefix
            continue

        # Also support legacy routers with empty prefix whose individual routes
        # declare /api/<slug>/... paths.
        routes = list(getattr(router, "routes", ()))
        if not prefix and any(
            _LEGACY_API_SLUG_RE.match(str(getattr(r, "path", "") or "")) is not None
            for r in routes
        ):
            new_router = copy.copy(router)
            new_routes = []
            for route in routes:
                route_path = str(getattr(route, "path", "") or "")
                r_match = _LEGACY_API_SLUG_RE.match(route_path)
                if r_match is not None:
                    slug = r_match.group(1)
                    legacy_prefix = f"/api/{slug}"
                    strip_prefix = "/api" if preserve_slug_namespace else legacy_prefix
                    target_prefix = (
                        f"{target_v1_prefix}/{slug}"
                        if preserve_slug_namespace
                        else target_v1_prefix
                    )
                    aliases[legacy_prefix] = target_prefix
                    new_routes.append(_rebase_route_path(route, strip_prefix))
                else:
                    new_routes.append(route)
            new_router.routes = new_routes
            normalized.append(new_router)
            continue

        normalized.append(router)

    return normalized, aliases


def plugin_ext_prefix(
    plugin_id: str,
    mount_base: str = PLUGIN_EXT_API_PREFIX,
) -> str:
    """Return the core-managed HTTP prefix for ``plugin_id``'s custom routes."""
    return f"{mount_base.rstrip('/')}/{plugin_id}"


def validate_plugin_router_prefixes(
    plugin_id: str,
    routers: Iterable[Any],
    *,
    mount_base: str = PLUGIN_EXT_API_PREFIX,
) -> None:
    """Reject plugin routers that declare absolute core prefixes or unsafe path segments."""
    mount_prefix = plugin_ext_prefix(plugin_id, mount_base=mount_base)
    for router in routers:
        prefix = str(getattr(router, "prefix", "") or "")
        validate_plugin_route_path(
            prefix, mount_prefix, label=f"'{plugin_id}' router prefix"
        )
        for route in getattr(router, "routes", ()):
            route_path = str(getattr(route, "path", "") or "")
            validate_plugin_route_path(
                route_path, mount_prefix, label=f"'{plugin_id}' route"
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
    mount_bases: Sequence[str] | None = None,
) -> None:
    """Validate plugin FastAPI routers under all configured core-managed mount prefixes."""
    if validator is None:
        from ...web.router_validation import validate_plugin_routes

        validator = validate_plugin_routes

    bases = tuple(
        dict.fromkeys(
            b.rstrip("/") for b in (mount_bases or (PLUGIN_EXT_API_PREFIX,)) if b
        )
    ) or (PLUGIN_EXT_API_PREFIX,)
    primary_base = bases[-1]

    prefixed_routers: list[tuple[str, Any]] = []
    for owner, routers in owner_routers.items():
        validate_plugin_router_prefixes(owner, routers, mount_base=primary_base)
        for mount_base in bases:
            mount_prefix = plugin_ext_prefix(owner, mount_base=mount_base)
            for router in routers:
                prefixed_routers.append((mount_prefix, router))

    extra_list = list(extra)
    if extra_list:
        if not extra_owner:
            raise ValueError(
                "extra_owner is required when validating extra plugin routers"
            )
        validate_plugin_router_prefixes(
            extra_owner, extra_list, mount_base=primary_base
        )
        for mount_base in bases:
            extra_prefix = plugin_ext_prefix(extra_owner, mount_base=mount_base)
            for router in extra_list:
                prefixed_routers.append((extra_prefix, router))

    mounted = {id(route) for routes in mounted_routes.values() for route in routes}
    base = (
        [route for route in web_app.routes if id(route) not in mounted]
        if web_app
        else []
    )
    validator(base, prefixed_routers, access_policy)
