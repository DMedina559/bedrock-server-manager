"""Pure plugin dependency resolution helpers independent of PluginManager."""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)


def sort_plugin_dependencies(
    plugin_classes: dict[str, Any],
    *,
    on_error: Callable[[str], None] | None = None,
) -> list[str]:
    """Topologically sort plugins by required and optional dependencies.

    Plugins with missing required dependencies or circular dependency chains
    are removed from ``plugin_classes`` and reported via ``on_error``.
    """
    visited: set[str] = set()
    temp_mark: set[str] = set()
    sorted_plugins: list[str] = []

    def visit(node: str) -> bool:
        if node in temp_mark:
            logger.error("Circular dependency detected involving plugin '%s'.", node)
            return False
        if node not in visited:
            temp_mark.add(node)
            p_class = plugin_classes.get(node)
            if p_class:
                for dep in getattr(p_class, "dependencies", []):
                    if dep not in plugin_classes:
                        logger.error(
                            "Plugin '%s' requires missing dependency '%s'.",
                            node,
                            dep,
                        )
                        temp_mark.remove(node)
                        return False
                    if not visit(dep):
                        temp_mark.remove(node)
                        return False

                for opt_dep in getattr(p_class, "optional_dependencies", []):
                    if opt_dep in plugin_classes:
                        visit(opt_dep)

            temp_mark.remove(node)
            visited.add(node)
            sorted_plugins.append(node)
        return True

    for p_name in list(plugin_classes.keys()):
        if p_name not in visited:
            if not visit(p_name):
                plugin_classes.pop(p_name, None)
                if on_error is not None:
                    on_error(p_name)

    return [p for p in sorted_plugins if p in plugin_classes]


def check_required_dependencies(
    plugin_name: str,
    dependencies: list[str],
    available: Mapping[str, Any],
) -> list[str]:
    """Return any missing required dependency names for ``plugin_name``."""
    return [dep for dep in dependencies if dep not in available]
