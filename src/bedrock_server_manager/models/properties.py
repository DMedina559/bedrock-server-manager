"""Serializable properties API and HTTP contracts."""

import math
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .common import ActionResponse, APIRequest, NonEmptyStr, ServerName, SuccessResponse


class PropertiesPayload(APIRequest):
    """Request model for updating server.properties."""

    properties: dict[str, str] = Field(
        ..., description="Dictionary of properties to set."
    )


class GetPropertiesRequest(APIRequest):
    server_name: ServerName


class GetPropertiesResponse(SuccessResponse):
    properties: dict[str, str]
    raw_content: str


class GetRawPropertiesRequest(APIRequest):
    server_name: ServerName


class GetRawPropertiesResponse(SuccessResponse):
    raw_content: str


class ValidatePropertyValueRequest(APIRequest):
    property_name: NonEmptyStr
    value: str


class ValidatePropertyValueResponse(SuccessResponse):
    valid: bool


class SetPropertiesRequest(APIRequest):
    server_name: ServerName
    properties_to_update: dict[str, str]
    restart_after_modify: bool = False


class SetPropertiesResponse(ActionResponse):
    server_name: ServerName


class BucketPacketLimitParams(BaseModel):
    """Parameters for Bedrock's ``BucketPacketLimitAlgorithm``."""

    drainRatePerSec: float = Field(
        ...,
        ge=0.0,
        le=10000.0,
        description="Bucket drain rate per second in [0.0, 10000.0].",
    )
    maxBucketSize: int = Field(
        ...,
        ge=1,
        le=10000,
        description="Maximum bucket size in [1, 10000].",
    )

    @field_validator("drainRatePerSec")
    @classmethod
    def _validate_finite_drain_rate(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("drainRatePerSec must be a finite number.")
        return value


class PacketLimitAlgorithm(BaseModel):
    """Algorithm entry in ``packetlimitconfig.json``."""

    name: Literal["BucketPacketLimitAlgorithm"] = "BucketPacketLimitAlgorithm"
    params: BucketPacketLimitParams


class PacketLimitGroup(BaseModel):
    """Rate limit group targeting one or more Minecraft packet IDs."""

    minecraftPacketIds: List[int] = Field(
        ...,
        min_length=1,
        description="List of non-negative Minecraft packet IDs.",
    )
    algorithm: PacketLimitAlgorithm

    @field_validator("minecraftPacketIds")
    @classmethod
    def _validate_packet_ids(cls, value: List[int]) -> List[int]:
        if any(pid < 0 for pid in value):
            raise ValueError("minecraftPacketIds must be non-negative integers.")
        return value


class PacketLimitConfig(BaseModel):
    """Structured representation of Bedrock's ``packetlimitconfig.json``."""

    limitGroups: List[PacketLimitGroup] = Field(default_factory=list)
    defaultAlgorithm: Optional[PacketLimitAlgorithm] = None


class PacketLimitConfigPayload(APIRequest):
    """HTTP payload for updating ``packetlimitconfig.json``."""

    config: PacketLimitConfig


class GetPacketLimitConfigRequest(APIRequest):
    """Request model for reading ``packetlimitconfig.json``."""

    server_name: ServerName


class GetPacketLimitConfigResponse(SuccessResponse):
    """Response model containing parsed and raw ``packetlimitconfig.json``."""

    server_name: ServerName
    exists: bool
    config: PacketLimitConfig
    raw_content: str = ""


class SetPacketLimitConfigRequest(APIRequest):
    """Request model for updating ``packetlimitconfig.json``."""

    server_name: ServerName
    config: PacketLimitConfig


class SetPacketLimitConfigResponse(ActionResponse):
    """Response model returned after updating ``packetlimitconfig.json``."""

    server_name: ServerName
    config: PacketLimitConfig


class ReloadPacketLimitConfigRequest(APIRequest):
    """Request model for hot-reloading ``packetlimitconfig.json`` on a running server."""

    server_name: ServerName


class ReloadPacketLimitConfigResponse(ActionResponse):
    """Response model returned after triggering ``reloadpacketlimitconfig``."""

    server_name: ServerName
    reloaded: bool = False
