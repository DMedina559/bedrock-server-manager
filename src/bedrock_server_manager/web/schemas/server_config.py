from typing import Dict, List, Literal, Optional

from pydantic import Field

from ...models.allowlist import AllowlistAddPayload, AllowlistRemovePayload
from ...models.common import APIResponse, ItemResult, SuccessResponse
from ...models.install import CustomZipInfo, InstallServerPayload
from ...models.permissions import PermissionsSetPayload, PlayerPermissionPayload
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


class PermissionsUpdateResponse(BaseApiResponse):
    """Response model for permissions update."""

    updated: int = Field(default=0, ge=0)
    outcomes: dict[str, ItemResult] = Field(default_factory=dict)
    errors: Optional[Dict[str, str]] = None


class InstallConfirmationResponse(APIResponse):
    status: Literal["confirm_needed"] = "confirm_needed"
    message: str
    server_name: str


class InstallationAcceptedResponse(TaskAcceptedResponse):
    server_name: str


InstallServerResponse = InstallConfirmationResponse | InstallationAcceptedResponse

__all__ = [
    "AllowlistAddPayload",
    "AllowlistRemovePayload",
    "CustomZipInfo",
    "CustomZipUploadResponse",
    "CustomZipsResponse",
    "InstallConfirmationResponse",
    "InstallServerPayload",
    "InstallServerResponse",
    "InstallationAcceptedResponse",
    "PermissionsSetPayload",
    "PermissionsUpdateResponse",
    "PlayerPermissionPayload",
    "PropertiesPayload",
]
