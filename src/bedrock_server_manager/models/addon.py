"""Serializable addon API and HTTP contracts."""

from typing import Literal

from pydantic import Field, field_validator

from .common import (
    ActionResponse,
    APIRequest,
    APIResponse,
    BatchOperationResponse,
    NonEmptyStr,
    PackType,
    ServerName,
    SuccessResponse,
)
from .storage import ContentFileInfo


class Subpack(APIResponse):
    folder_name: str
    name: str | None = None
    memory_tier: int | None = None


class InstalledAddon(APIResponse):
    name: str
    uuid: str
    version: list[int]
    status: Literal["ACTIVE", "INACTIVE", "ORPHANED"]
    path: str | None = None
    subpacks: list[Subpack] = Field(default_factory=list)
    icon: str | None = None
    active_subpack: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)


class InstalledAddons(APIResponse):
    behavior_packs: list[InstalledAddon] = Field(default_factory=list)
    resource_packs: list[InstalledAddon] = Field(default_factory=list)


class AddonActionItem(APIRequest):
    """Identifies one installed addon pack for a batch action."""

    pack_uuid: NonEmptyStr = Field(..., description="The UUID of the pack.")
    pack_type: PackType = Field(
        ..., description="The type of the pack: 'behavior' or 'resource'."
    )


class AddonBatchActionPayload(APIRequest):
    """Request model for batch addon mutations (enable, disable, uninstall)."""

    addons: list[AddonActionItem] = Field(
        ...,
        min_length=1,
        description="One or more addons to modify in a single batch.",
    )
    stop_start_server: bool = Field(
        default=False,
        description="Stop the server before applying addon changes and restart it afterward.",
    )
    restart_only_on_success: bool = Field(
        default=True,
        description="Only restart the server after stopping if the operation succeeds.",
    )

    @field_validator("addons")
    @classmethod
    def validate_unique_addons(
        cls, value: list[AddonActionItem]
    ) -> list[AddonActionItem]:
        seen: set[tuple[str, str]] = set()
        for item in value:
            key = (item.pack_type, item.pack_uuid.lower())
            if key in seen:
                raise ValueError(
                    f"Duplicate addon entry for {item.pack_type} pack '{item.pack_uuid}'."
                )
            seen.add(key)
        return value


class AddonInstallPayload(APIRequest):
    """Request model for batch installing addon archive files."""

    files: list[NonEmptyStr] = Field(
        ...,
        min_length=1,
        description="One or more .mcaddon or .mcpack filenames from the content addons directory.",
    )
    stop_start_server: bool = Field(
        default=False,
        description="Stop the server before installing addons and restart it afterward.",
    )
    restart_only_on_success: bool = Field(
        default=True,
        description="Only restart the server after stopping if installation succeeds.",
    )

    @field_validator("files")
    @classmethod
    def validate_unique_files(cls, value: list[NonEmptyStr]) -> list[NonEmptyStr]:
        seen: set[str] = set()
        for filename in value:
            key = filename.lower()
            if key in seen:
                raise ValueError(f"Duplicate addon filename '{filename}'.")
            seen.add(key)
        return value


class AddonSubpackPayload(AddonActionItem):
    """Request model for changing the active subpack of an addon."""

    subpack_name: NonEmptyStr = Field(
        ..., description="The folder name of the subpack to activate."
    )
    stop_start_server: bool = Field(
        default=False,
        description="Stop the server before updating the subpack and restart it afterward.",
    )
    restart_only_on_success: bool = Field(
        default=True,
        description="Only restart the server after stopping if the update succeeds.",
    )


class AddonReorderPayload(APIRequest):
    """Request model for reordering active addons."""

    pack_type: PackType = Field(
        ..., description="The type of the pack: 'behavior' or 'resource'."
    )
    uuids: list[NonEmptyStr] = Field(
        ...,
        description="The exact list of currently active UUIDs in the new desired order.",
    )
    stop_start_server: bool = Field(
        default=False,
        description="Stop the server before reordering addons and restart it afterward.",
    )
    restart_only_on_success: bool = Field(
        default=True,
        description="Only restart the server after stopping if the reorder succeeds.",
    )


class ListAvailableAddonsRequest(APIRequest):
    pass


class ListAvailableAddonsResponse(SuccessResponse):
    files: list[str]
    items: list[ContentFileInfo] = Field(default_factory=list)


class ImportAddonRequest(APIRequest):
    server_name: ServerName
    addon_file_paths: list[NonEmptyStr] = Field(..., min_length=1)
    stop_start_server: bool = False
    restart_only_on_success: bool = True

    @field_validator("addon_file_paths")
    @classmethod
    def validate_unique_paths(cls, value: list[NonEmptyStr]) -> list[NonEmptyStr]:
        seen: set[str] = set()
        for path in value:
            key = path.lower()
            if key in seen:
                raise ValueError(f"Duplicate addon file path '{path}'.")
            seen.add(key)
        return value


class ImportAddonResponse(BatchOperationResponse):
    pass


class ListInstalledAddonsRequest(APIRequest):
    server_name: ServerName


class ListInstalledAddonsResponse(SuccessResponse):
    addons: InstalledAddons


class EnableAddonRequest(AddonBatchActionPayload):
    server_name: ServerName


class EnableAddonResponse(BatchOperationResponse):
    pass


class DisableAddonRequest(AddonBatchActionPayload):
    server_name: ServerName


class DisableAddonResponse(BatchOperationResponse):
    pass


class UpdateSubpackRequest(AddonSubpackPayload):
    server_name: ServerName


class UpdateSubpackResponse(ActionResponse):
    server_name: ServerName


class UninstallAddonRequest(AddonBatchActionPayload):
    server_name: ServerName


class UninstallAddonResponse(BatchOperationResponse):
    pass


class ReorderAddonsRequest(AddonReorderPayload):
    server_name: ServerName


class ReorderAddonsResponse(ActionResponse):
    server_name: ServerName
