"""BSM-specific plugin and theme artifact handlers for MarketplaceService."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from ..error import OperationConflictError
from ..foundation.concurrency import run_in_thread
from ..marketplace.protocols import ArtifactHandlerProtocol, MarketplaceHostProtocol
from ..plugins.host.installer import (
    install_uploaded_plugin,
    validate_plugin_identifier,
)
from ..web.themes import (
    get_themes_dir,
    install_theme_stream,
    list_installed_custom_themes,
    validate_theme_stem,
)

if TYPE_CHECKING:
    from ..plugins.host.plugin_manager import PluginManager


class BSMThemeArtifactHandler:
    """Install and list custom CSS themes for BSM's marketplace."""

    def validate_id(self, item_id: str) -> str:
        return validate_theme_stem(item_id)

    async def install(
        self,
        *,
        host: MarketplaceHostProtocol,
        artifact_path: Path,
        filename: str,
        overwrite: bool,
        max_bytes: int,
    ) -> str:
        themes_dir = get_themes_dir(host.settings)

        def _install() -> str:
            with artifact_path.open("rb") as fh:
                installed_name, _, _ = install_theme_stream(
                    themes_dir,
                    fh,
                    filename,
                    overwrite=overwrite,
                    max_bytes=max_bytes,
                )
            return installed_name

        try:
            return await run_in_thread(_install)
        except FileExistsError as error:
            raise OperationConflictError(str(error)) from error

    async def list_installed(self, host: MarketplaceHostProtocol) -> Any:
        themes_dir_raw = host.settings.get("paths.themes")
        return await run_in_thread(list_installed_custom_themes, themes_dir_raw)


class BSMPluginArtifactHandler:
    """Install and list BSM plugins for BSM's marketplace."""

    def validate_id(self, item_id: str) -> str:
        return validate_plugin_identifier(item_id)

    async def install(
        self,
        *,
        host: MarketplaceHostProtocol,
        artifact_path: Path,
        filename: str,
        overwrite: bool,
        max_bytes: int,
    ) -> Any:
        try:
            with artifact_path.open("rb") as fh:
                return await install_uploaded_plugin(
                    cast("PluginManager", host.plugin_manager),
                    fh,
                    filename,
                    overwrite=overwrite,
                    max_bytes=max_bytes,
                )
        except FileExistsError as error:
            raise OperationConflictError(str(error)) from error

    async def list_installed(self, host: MarketplaceHostProtocol) -> Any:
        return host.plugin_manager.plugin_config


def default_bsm_artifact_handlers() -> dict[str, ArtifactHandlerProtocol]:
    """Return BSM's default marketplace artifact handler map."""
    return {
        "plugin": BSMPluginArtifactHandler(),
        "theme": BSMThemeArtifactHandler(),
    }
