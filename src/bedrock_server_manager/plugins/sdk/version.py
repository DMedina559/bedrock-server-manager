"""Plugin API version contract and PEP 440 compatibility checks.

Pure leaf module with no internal package dependencies so both the plugin SDK
and the HTTP version registry can import it without crossing layer boundaries.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Literal
from urllib.parse import unquote

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

PLUGIN_API_VERSION: str = "1.0"
DEFAULT_LEGACY_PLUGIN_API_SPECIFIER: str = ">=1.0,<2.0"
PLUGIN_EXT_API_PREFIX: str = "/api/v1/ext"
_ACTIVE_PLUGIN_EXT_PREFIX: ContextVar[str] = ContextVar(
    "bsm_active_plugin_ext_prefix", default=PLUGIN_EXT_API_PREFIX
)


def get_active_plugin_ext_prefix() -> str:
    """Return the active HTTP mount base for plugin extensions."""
    return _ACTIVE_PLUGIN_EXT_PREFIX.get()


@contextmanager
def use_plugin_ext_prefix(mount_base: str) -> Iterator[None]:
    """Temporarily override the HTTP mount base used when constructing ``PluginContext``."""
    token = _ACTIVE_PLUGIN_EXT_PREFIX.set(
        mount_base.rstrip("/") or PLUGIN_EXT_API_PREFIX
    )
    try:
        yield
    finally:
        _ACTIVE_PLUGIN_EXT_PREFIX.reset(token)


FORBIDDEN_PLUGIN_ROUTE_PREFIXES: tuple[str, ...] = (
    "/api",
    "/auth",
    "/audit-log",
    "/ws",
    "/docs",
    "/app",
    "/static",
    "/themes",
    "/image",
)


def validate_plugin_route_path(
    path: str,
    mount_prefix: str,
    *,
    label: str = "router prefix",
) -> None:
    """Reject unsafe characters, traversal, or core-reserved prefixes on plugin routes.

    :param path: Relative router prefix or route path declared by a plugin.
    :param mount_prefix: Core-managed mount prefix (``/api/v1/ext/<plugin_id>``).
    :param label: Human-readable descriptor for error messages.
    :raises ValueError: If ``path`` is malformed or attempts to claim a reserved prefix.
    """
    if not path:
        return
    if not path.startswith("/"):
        raise ValueError(
            f"Plugin {label} '{path}' must start with '/' (core mounts routes under '{mount_prefix}')."
        )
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
    lowered = decoded.lower()
    if any(
        lowered == reserved or lowered.startswith(reserved + "/")
        for reserved in FORBIDDEN_PLUGIN_ROUTE_PREFIXES
    ):
        raise ValueError(
            f"Plugin {label} '{path}' must be relative; core mounts plugin routes "
            f"automatically under '{mount_prefix}'."
        )


@dataclass(frozen=True)
class PluginApiCompatibility:
    """Result of evaluating a plugin's ``plugin_api_version`` declaration."""

    compatible: bool
    declared: str | None
    effective_specifier: str
    core_version: str = PLUGIN_API_VERSION
    deprecated_legacy: bool = False
    reason: str | None = None
    status: Literal["compatible", "legacy_deprecated", "incompatible", "unknown"] = (
        "compatible"
    )


def validate_plugin_version(raw: object) -> str:
    """Validate a plugin's ``version`` declaration using PEP 440 parsing.

    :param raw: Raw ``version`` attribute declared on a plugin class.
    :returns: Stripped valid PEP 440 version string.
    :raises ValueError: If ``raw`` is missing, ``"N/A"``, or not a valid PEP 440 version.
    """
    if not isinstance(raw, str):
        raise ValueError("Plugin 'version' must be a non-empty PEP 440 version string.")
    text = raw.strip()
    if not text or text == "N/A":
        raise ValueError(
            "Plugin must define a non-empty 'version' class attribute (not 'N/A')."
        )
    try:
        Version(text)
    except InvalidVersion as error:
        raise ValueError(
            f"Invalid plugin version '{raw}': must be a valid PEP 440 version (e.g. '1.0.0')."
        ) from error
    return text


def parse_plugin_api_specifier(raw: str) -> SpecifierSet:
    """Parse a plugin API version declaration into a PEP 440 ``SpecifierSet``.

    Accepts standard PEP 440 specifiers (for example ``">=1.0,<2.0"`` or
    ``"~=1.0"``) as well as a bare version string. A plain two-segment
    ``major.minor`` version (for example ``"1.0"`` with no epoch, prerelease,
    post-release, dev, or local qualifiers) is expanded to the major-line
    range ``">=major.minor,<(major+1).0"``; any qualified or 3+-segment bare
    version is preserved verbatim as ``"==<version>"``.

    :param raw: Raw ``plugin_api_version`` string declared by a plugin.
    :returns: Parsed :class:`packaging.specifiers.SpecifierSet`.
    :raises ValueError: If ``raw`` is empty or not a valid PEP 440 specifier.
    """
    text = raw.strip()
    if not text:
        raise ValueError("plugin_api_version cannot be empty.")
    try:
        return SpecifierSet(text)
    except InvalidSpecifier:
        try:
            parsed = Version(text)
        except InvalidVersion as error:
            raise ValueError(
                f"Invalid plugin_api_version specifier '{raw}': must be a valid PEP 440 specifier (e.g. '>=1.0,<2.0')."
            ) from error
        is_plain_major_minor = (
            len(parsed.release) == 2
            and parsed.epoch == 0
            and not parsed.is_prerelease
            and not parsed.is_postrelease
            and not parsed.is_devrelease
            and parsed.local is None
        )
        if is_plain_major_minor:
            return SpecifierSet(
                f">={parsed.major}.{parsed.minor},<{parsed.major + 1}.0"
            )
        return SpecifierSet(f"=={parsed}")


def check_plugin_api_compatibility(
    declared: object,
    *,
    core_version: str = PLUGIN_API_VERSION,
) -> PluginApiCompatibility:
    """Evaluate whether a plugin's declared API version is compatible with core.

    Plugins that omit ``plugin_api_version`` (``None``) are treated as legacy
    v1.x plugins matching ``DEFAULT_LEGACY_PLUGIN_API_SPECIFIER`` with
    ``deprecated_legacy=True``.

    :param declared: The plugin class's ``plugin_api_version`` attribute, or ``None``.
    :param core_version: Core :data:`PLUGIN_API_VERSION` to match against.
    :returns: Structured :class:`PluginApiCompatibility` verdict.
    """
    core = Version(core_version)

    if declared is None:
        legacy_spec = SpecifierSet(DEFAULT_LEGACY_PLUGIN_API_SPECIFIER)
        if core in legacy_spec:
            return PluginApiCompatibility(
                compatible=True,
                declared=None,
                effective_specifier=DEFAULT_LEGACY_PLUGIN_API_SPECIFIER,
                core_version=core_version,
                deprecated_legacy=True,
                reason=(
                    f"Plugin omits plugin_api_version; defaulting to legacy "
                    f"'{DEFAULT_LEGACY_PLUGIN_API_SPECIFIER}' compatibility."
                ),
                status="legacy_deprecated",
            )
        return PluginApiCompatibility(
            compatible=False,
            declared=None,
            effective_specifier=DEFAULT_LEGACY_PLUGIN_API_SPECIFIER,
            core_version=core_version,
            deprecated_legacy=True,
            reason=(
                f"Legacy plugin omits plugin_api_version (assumed "
                f"{DEFAULT_LEGACY_PLUGIN_API_SPECIFIER}), which is incompatible "
                f"with core Plugin API {core_version}."
            ),
            status="incompatible",
        )

    if not isinstance(declared, str):
        return PluginApiCompatibility(
            compatible=False,
            declared=str(declared),
            effective_specifier="",
            core_version=core_version,
            deprecated_legacy=False,
            reason=(
                f"Invalid plugin_api_version value {declared!r}; expected a "
                f"PEP 440 version specifier string (e.g. '>=1.0,<2.0')."
            ),
            status="incompatible",
        )

    try:
        spec = parse_plugin_api_specifier(declared)
    except ValueError as error:
        return PluginApiCompatibility(
            compatible=False,
            declared=declared,
            effective_specifier="",
            core_version=core_version,
            deprecated_legacy=False,
            reason=str(error),
            status="incompatible",
        )

    if core in spec:
        return PluginApiCompatibility(
            compatible=True,
            declared=declared.strip(),
            effective_specifier=str(spec),
            core_version=core_version,
            deprecated_legacy=False,
            reason=None,
            status="compatible",
        )

    return PluginApiCompatibility(
        compatible=False,
        declared=declared.strip(),
        effective_specifier=str(spec),
        core_version=core_version,
        deprecated_legacy=False,
        reason=(
            f"Plugin requires Plugin API '{declared.strip()}', but core provides "
            f"Plugin API '{core_version}'."
        ),
        status="incompatible",
    )


__all__ = [
    "DEFAULT_LEGACY_PLUGIN_API_SPECIFIER",
    "FORBIDDEN_PLUGIN_ROUTE_PREFIXES",
    "PLUGIN_API_VERSION",
    "PLUGIN_EXT_API_PREFIX",
    "PluginApiCompatibility",
    "check_plugin_api_compatibility",
    "get_active_plugin_ext_prefix",
    "parse_plugin_api_specifier",
    "use_plugin_ext_prefix",
    "validate_plugin_route_path",
]
