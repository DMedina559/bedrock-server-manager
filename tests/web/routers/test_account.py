"""
Integration tests for the account router endpoints.
"""

from httpx2 import AsyncClient

from bedrock_server_manager.db.models import User as UserModel


async def test_get_account_api_unauthorized(unauth_client: AsyncClient):
    """Test getting account details without authentication."""
    response = await unauth_client.get("/api/v1/account")
    assert response.status_code == 401


async def test_get_account_api_success(auth_client: AsyncClient, test_user: UserModel):
    """Test getting account details with valid authentication."""
    response = await auth_client.get("/api/v1/account")
    assert response.status_code == 200
    data = response.json()
    assert data["username"] == test_user.username
    assert data["role"] == test_user.role


async def test_post_update_theme_success(
    auth_client: AsyncClient, test_user: UserModel, db_session
):
    """Test updating user theme successfully."""
    response = await auth_client.post(
        "/api/v1/account/theme",
        json={"theme": "dark"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"

    # Verify DB update
    await db_session.refresh(test_user)
    assert test_user.theme == "dark"


async def test_post_update_profile_success(
    auth_client: AsyncClient, test_user: UserModel, db_session
):
    """Test updating user profile successfully."""
    response = await auth_client.post(
        "/api/v1/account/profile",
        json={"full_name": "Test User Full", "email": "test@example.com"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"

    # Verify DB update
    await db_session.refresh(test_user)
    assert test_user.full_name == "Test User Full"
    assert test_user.email == "test@example.com"


async def test_post_change_password_success(
    auth_client: AsyncClient, test_user: UserModel, db_session
):
    """Test changing user password successfully."""
    response = await auth_client.post(
        "/api/v1/account/change-password",
        json={
            "current_password": "testpassword",
            "new_password": "new secure passphrase",
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"

    from bedrock_server_manager.web.security.auth import verify_password

    await db_session.refresh(test_user)
    assert verify_password("new secure passphrase", str(test_user.hashed_password))


async def test_post_change_password_incorrect_current(
    auth_client: AsyncClient, test_user: UserModel
):
    """Test changing password with incorrect current password."""
    response = await auth_client.post(
        "/api/v1/account/change-password",
        json={
            "current_password": "wrongpassword",
            "new_password": "new secure passphrase",
        },
    )
    assert response.status_code == 400
    assert "Incorrect current password" in response.json()["error"]["message"]


async def test_post_change_password_validation_error(auth_client: AsyncClient):
    """Test changing password with missing fields."""
    response = await auth_client.post(
        "/api/v1/account/change-password",
        json={"current_password": "testpassword"},  # missing new_password
    )
    assert response.status_code == 422
