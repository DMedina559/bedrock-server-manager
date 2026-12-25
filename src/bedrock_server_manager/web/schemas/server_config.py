from typing import List, Literal

from pydantic import Field

from ...models.allowlist import (
    AllowlistAddPayload,
    AllowlistPlayerPayload,
    AllowlistRemovePayload,
)
from ...models.common import APIResponse, SuccessResponse
from ...models.install import CustomZipInfo, InstallServerPayload
from ...models.permissions import (
    PermissionsRemovePayload,
    PermissionsSetPayload,
    PlayerPermissionPayload,
)
from ...models.properties import PropertiesPayload
from .base import BaseApiResponse, TaskAcceptedResponse


class CustomZipsResponse(BaseApiResponse):
    """Response model for custom zips list."""

    custom_zips: List[str]
    items: List[CustomZipInfo] = Field(default_factory=list)


class CustomZipUploadResponse(SuccessResponse):
    """Response model for uploading a custom Bedrock server install ZIP."""

    filename: str
    size_bytes: int = Field(ge=0)
    detected_version: str


class InstallConfirmationResponse(APIResponse):
    status: Literal["confirm_needed"] = "confirm_needed"
    message: str
    server_name: str


class InstallationAcceptedResponse(TaskAcceptedResponse):
    server_name: str


InstallServerResponse = InstallConfirmationResponse | InstallationAcceptedResponse

__all__ = [
    "AllowlistAddPayload",
    "AllowlistPlayerPayload",
    "AllowlistRemovePayload",
    "CustomZipInfo",
    "CustomZipUploadResponse",
    "CustomZipsResponse",
    "InstallConfirmationResponse",
    "InstallServerPayload",
    "InstallServerResponse",
    "InstallationAcceptedResponse",
    "PermissionsRemovePayload",
    "PermissionsSetPayload",
    "PlayerPermissionPayload",
    "PropertiesPayload",
]
