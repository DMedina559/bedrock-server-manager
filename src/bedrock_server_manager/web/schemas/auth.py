from typing import Literal, Optional

from pydantic import Field

from ...models.common import APIRequest, APIResponse, NewPassword, ResourceID, UserRole


class GenerateTokenPayload(APIRequest):
    """Request payload for generating a registration token.

    :ivar role: The role to assign to the user registering with this token.
    :ivar permission_mode: Whether the invited account inherits role grants or uses custom permissions.
    :ivar permissions: Explicit permissions granted when ``permission_mode`` is ``"custom"``.
    """

    role: UserRole
    permission_mode: Literal["role", "custom"] = "role"
    permissions: list[str] = Field(default_factory=list, max_length=256)


class TokenResponse(APIResponse):
    """Response model for successful authentication, providing an access token."""

    status: Literal["success"] = "success"
    access_token: str = Field(
        description="Bearer JWT; empty in explicitly negotiated cookie mode, where the credential is HttpOnly"
    )
    trusted_device_token: str | None = Field(
        default=None,
        description="One-time remembered-device credential; omitted in cookie mode. Store only when explicitly requested.",
    )
    trusted_device_expires_at: int | None = None
    token_type: Literal["bearer"] = "bearer"
    message: Optional[str] = None


class UserLoginPayload(APIRequest):
    """Request model for user login credentials."""

    username: str = Field(..., min_length=1, max_length=80)
    password: NewPassword
    remember_me: bool = Field(default=False)


class PasskeyLoginOptionsRequest(APIRequest):
    """Optional username hint when requesting WebAuthn authentication options."""

    username: str | None = Field(default=None, max_length=80)


class PasskeyLoginVerifyRequest(APIRequest):
    """WebAuthn assertion payload for passwordless passkey login."""

    challenge_id: ResourceID
    credential: dict
    remember_me: bool = Field(default=False)
