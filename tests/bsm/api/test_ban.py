import pytest
from pydantic import ValidationError
from sqlalchemy import select

from bedrock_server_manager.api.ban import (
    add_server_ban,
    get_server_bans,
    remove_server_ban,
)
from bedrock_server_manager.db.models import Server, ServerBan
from bedrock_server_manager.error import BSMError
from bedrock_server_manager.models import (
    AddServerBanRequest,
    BanPlayerPayload,
    GetServerBansRequest,
    RemoveServerBanRequest,
)


async def test_add_server_ban_success(app_context, db_session):
    """Test add_server_ban adds a batch of bans to the database."""
    server = Server(server_name="test_server", installed_version="1.0")
    db_session.add(server)
    await db_session.commit()

    result = await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[
                BanPlayerPayload(xuid="100123", name="bad_player", reason="griefing")
            ],
        ),
        app_context=app_context,
    )

    assert result.status == "success"
    assert result.applied == ["100123"]
    assert result.skipped == []

    db_session.expire_all()
    res = await db_session.execute(select(ServerBan).filter_by(xuid="100123"))
    ban = res.scalars().first()
    assert ban is not None
    assert ban.player_name == "bad_player"
    assert ban.reason == "griefing"


async def test_add_server_ban_update_and_skip_unchanged(app_context, db_session):
    """Test add_server_ban updates modified bans and skips unchanged entries."""
    server = Server(server_name="test_server", installed_version="1.0")
    db_session.add(server)
    await db_session.commit()

    await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[
                BanPlayerPayload(xuid="100123", name="bad_player", reason="old reason")
            ],
        ),
        app_context=app_context,
    )

    updated = await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[
                BanPlayerPayload(xuid="100123", name="bad_player", reason="new reason")
            ],
        ),
        app_context=app_context,
    )
    assert updated.status == "success"
    assert updated.applied == ["100123"]

    unchanged = await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[
                BanPlayerPayload(xuid="100123", name="bad_player", reason="new reason")
            ],
        ),
        app_context=app_context,
    )
    assert unchanged.status == "skipped"
    assert unchanged.applied == []
    assert unchanged.skipped == ["100123"]

    db_session.expire_all()
    res = await db_session.execute(select(ServerBan).filter_by(xuid="100123"))
    ban = res.scalars().first()
    assert ban is not None
    assert ban.reason == "new reason"


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (AddServerBanRequest, {"server_name": "", "players": []}),
        (AddServerBanRequest, {"server_name": "test_server", "players": []}),
        (
            AddServerBanRequest,
            {
                "server_name": "test_server",
                "players": [
                    {"xuid": "123", "name": "p1"},
                    {"xuid": "123", "name": "p2"},
                ],
            },
        ),
        (RemoveServerBanRequest, {"server_name": "", "players": ["123"]}),
        (RemoveServerBanRequest, {"server_name": "test_server", "players": []}),
        (
            RemoveServerBanRequest,
            {"server_name": "test_server", "players": ["123", "123"]},
        ),
        (GetServerBansRequest, {"server_name": ""}),
    ],
)
def test_server_ban_requests_reject_invalid_args(model, payload):
    """Ban request models reject empty lists, missing fields, and duplicate XUIDs."""
    with pytest.raises(ValidationError):
        model.model_validate(payload)


async def test_add_server_ban_server_missing(app_context):
    """Test add_server_ban raises against a non-existent database server."""
    with pytest.raises(BSMError):
        await add_server_ban(
            request=AddServerBanRequest(
                server_name="ghost_server",
                players=[BanPlayerPayload(xuid="100123", name="banned")],
            ),
            app_context=app_context,
        )


async def test_add_server_ban_no_db(app_context):
    """Test add_server_ban cleanly fails if DB is uninitialized."""
    app_context._storage = None
    app_context._server_service = None
    with pytest.raises(BSMError):
        await add_server_ban(
            request=AddServerBanRequest(
                server_name="test_server",
                players=[BanPlayerPayload(xuid="100123", name="banned")],
            ),
            app_context=app_context,
        )


async def test_remove_server_ban_batch_and_skipped(app_context, db_session):
    """Test remove_server_ban drops existing bans and reports missing XUIDs as skipped."""
    server = Server(server_name="test_server", installed_version="1.0")
    db_session.add(server)
    await db_session.commit()

    await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[BanPlayerPayload(xuid="100123", name="bad_player")],
        ),
        app_context=app_context,
    )

    result = await remove_server_ban(
        request=RemoveServerBanRequest(
            server_name="test_server", players=["100123", "xuid_missing"]
        ),
        app_context=app_context,
    )
    assert result.status == "partial"
    assert result.applied == ["100123"]
    assert result.skipped == ["xuid_missing"]

    db_session.expire_all()
    res = await db_session.execute(select(ServerBan).filter_by(xuid="100123"))
    assert res.scalars().first() is None


async def test_get_server_bans_success(app_context, db_session):
    """Test get_server_bans returns all bans for the server."""
    server = Server(server_name="test_server", installed_version="1.0")
    db_session.add(server)
    await db_session.commit()

    await add_server_ban(
        request=AddServerBanRequest(
            server_name="test_server",
            players=[
                BanPlayerPayload(xuid="100001", name="p1"),
                BanPlayerPayload(xuid="100002", name="p2"),
            ],
        ),
        app_context=app_context,
    )

    result = await get_server_bans(
        request=GetServerBansRequest(server_name="test_server"),
        app_context=app_context,
    )
    assert result.status == "success"
    assert {(ban.xuid, ban.player_name) for ban in result.bans} == {
        ("100001", "p1"),
        ("100002", "p2"),
    }
