import pyotp
from sqlalchemy import update

from bedrock_server_manager.db.models import LoginSession
from bedrock_server_manager.web.hosting.runtime import WebRunOptions, WebRuntime
from bedrock_server_manager.web.main import create_server


def attach_runtime(app_context, test_app):
    runtime = WebRuntime()
    server = create_server(app_context, WebRunOptions(), runtime)
    test_app.state.web_runtime = runtime
    runtime.ready()
    return runtime, server


async def issue_token(client, payload):
    response = await client.post("/api/v1/account/tokens", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def login(
    client, username="testuser", password="testpassword", *, headers=None, **data
):
    return await client.post(
        "/api/v1/auth/token",
        data={"username": username, "password": password, **data},
        headers=headers,
    )


async def expire_recent_auth(app_context, session_id=None):
    """Expire recent interactive verification on one or all LoginSession rows."""
    async with app_context.storage.transaction() as session:
        stmt = update(LoginSession).values(verified_at=0)
        if session_id is not None:
            stmt = stmt.where(LoginSession.id == session_id)
        await session.execute(stmt)


async def enroll_totp(client):
    """Enroll and confirm TOTP MFA for the authenticated client; return (secret, recovery_codes)."""
    enroll = await client.post("/api/v1/account/security/mfa/enroll")
    assert enroll.status_code == 200, enroll.text
    secret = enroll.json()["secret"]
    confirm = await client.post(
        "/api/v1/account/security/mfa/confirm",
        json={"code": pyotp.TOTP(secret).now()},
    )
    assert confirm.status_code == 200, confirm.text
    return secret, confirm.json()["recovery_codes"]


async def task_result(client, context, response, wait_for_task):
    """Wait for a 202 background task response to complete and return its result payload."""
    assert response.status_code == 202, response.text
    identifier = response.json()["task_id"]
    await wait_for_task(context, identifier)
    snapshot = await client.get(f"/api/v1/tasks/status/{identifier}")
    body = snapshot.json()
    assert body["status"] == "completed", body
    return body["result"]


async def finish_task(manager, task_id):
    """Await completion of a TaskManager task and drain its background notification tasks."""
    import asyncio

    async with asyncio.timeout(5):
        future = manager.futures.get(task_id)
        if future is not None:
            await asyncio.gather(future, return_exceptions=True)
        await asyncio.sleep(0)
        while manager._background_tasks:
            updates = list(manager._background_tasks)
            await asyncio.gather(*updates)
            manager._background_tasks.difference_update(updates)
        snapshot = await manager.get_task(task_id)
        assert snapshot.status in {"completed", "failed", "cancelled"}
        return snapshot


SCOPED_SETTINGS_PLUGIN_SOURCE = """
from pydantic import BaseModel, ConfigDict, Field
from bedrock_server_manager import PluginBase
class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    a: int = Field(default=1, ge=0, le=10)
    b: bool = False
class Own(BaseModel):
    enabled: bool = True
class TestPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    settings_model = Own
    global_settings_model = Profile
    server_settings_model = Profile
"""
