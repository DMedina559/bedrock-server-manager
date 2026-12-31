import pytest
from fastapi import Depends, FastAPI
from httpx2 import ASGITransport, AsyncClient

from bedrock_server_manager.web.deps.auth import (
    get_current_user,
    get_current_user_optional,
)
from bedrock_server_manager.web.schemas import UserResponse


@pytest.fixture
def auth_test_app(app_context):
    """Create a minimal FastAPI app to test auth dependencies directly."""
    app = FastAPI()
    app.state.app_context = app_context

    @app.get("/optional")
    async def optional_route(user: UserResponse = Depends(get_current_user_optional)):
        return {"user": user.model_dump() if user else None}

    @app.get("/required")
    async def required_route(user: UserResponse = Depends(get_current_user)):
        return {"user": user.model_dump()}

    return app


@pytest.fixture
async def unauth_client_test(auth_test_app):
    async with AsyncClient(
        transport=ASGITransport(app=auth_test_app),
        base_url="http://testserver",
        follow_redirects=True,
    ) as client:
        yield client


@pytest.fixture
async def auth_client_test(auth_test_app, app_context, test_user):
    from bedrock_server_manager.web.security.auth import create_access_token

    token = await create_access_token(app_context, {"sub": test_user.username})
    async with AsyncClient(
        transport=ASGITransport(app=auth_test_app),
        base_url="http://testserver",
        follow_redirects=True,
    ) as client:
        client.cookies.set("access_token_cookie", token)
        yield client


async def test_get_current_user_optional_no_token(unauth_client_test):
    """Test get_current_user_optional without any token returns None."""
    response = await unauth_client_test.get("/optional")
    assert response.status_code == 200
    assert response.json() == {"user": None}


async def test_get_current_user_optional_with_token(auth_client_test, test_user):
    """Test get_current_user_optional with a valid token returns the user."""
    response = await auth_client_test.get("/optional")
    assert response.status_code == 200
    data = response.json()
    assert data["user"] is not None
    assert data["user"]["username"] == test_user.username


async def test_get_current_user_no_token(unauth_client_test):
    """Test get_current_user without token raises 401."""
    response = await unauth_client_test.get("/required")
    assert response.status_code == 401


async def test_get_current_user_with_token(auth_client_test, test_user):
    """Test get_current_user with token returns user."""
    response = await auth_client_test.get("/required")
    assert response.status_code == 200
    assert response.json()["user"]["username"] == test_user.username


async def test_get_current_user_optional_bearer_token(
    auth_test_app, app_context, test_user
):
    """Test get_current_user_optional with a bearer token."""
    from bedrock_server_manager.web.security.auth import create_access_token

    token = await create_access_token(app_context, {"sub": test_user.username})

    async with AsyncClient(
        transport=ASGITransport(app=auth_test_app),
        base_url="http://testserver",
        follow_redirects=True,
    ) as client:
        response = await client.get(
            "/optional", headers={"Authorization": f"Bearer {token}"}
        )

        assert response.status_code == 200
        data = response.json()
        assert data["user"] is not None
        assert data["user"]["username"] == test_user.username
