"""Plugin API version contract and PEP 440 compatibility checks.

Pure leaf module with no internal package dependencies so both the plugin SDK
and the HTTP version registry can import it without crossing layer boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

PLUGIN_API_VERSION: str = "1.0"
DEFAULT_LEGACY_PLUGIN_API_SPECIFIER: str = ">=1.0,<2.0"
PLUGIN_EXT_API_PREFIX: str = "/api/v1/ext"


@dataclass(frozen=True)
class PluginApiCompatibility:
    """Result of evaluating a plugin's ``plugin_api_version`` declaration."""

    compatible: bool
    declared: str | None
    effective_specifier: str
    core_version: str = PLUGIN_API_VERSION
    deprecated_legacy: bool = False
    reason: str | None = None
    status: Literal["compatible", "legacy_deprecated", "incompatible"] = "compatible"


def parse_plugin_api_specifier(raw: str) -> SpecifierSet:
    """Parse a plugin API version declaration into a PEP 440 ``SpecifierSet``.

    Accepts standard PEP 440 specifiers (for example ``">=1.0,<2.0"`` or
    ``"~=1.0"``) as well as a bare major.minor version string (for example
    ``"1.0"``), which is normalized to ``"==1.0.*"`` if it has two segments or
    ``"==<version>"`` otherwise.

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
        if len(parsed.release) == 2:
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
    "PLUGIN_API_VERSION",
    "PLUGIN_EXT_API_PREFIX",
    "PluginApiCompatibility",
    "check_plugin_api_compatibility",
    "parse_plugin_api_specifier",
]
