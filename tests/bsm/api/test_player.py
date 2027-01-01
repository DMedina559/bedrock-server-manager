from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.allowlist import add_to_allowlist, get_allowlist
from bedrock_server_manager.api.ban import add_server_ban, get_server_bans
from bedrock_server_manager.api.permissions import get_permissions, set_permissions
from bedrock_server_manager.api.player import (
    add_players_manually,
    delete_player_custom_value,
    get_all_known_players,
    get_player,
    get_player_custom_value,
    get_player_history,
    link_player_user,
    remove_players,
    scan_and_update_player_db,
    set_player_custom_value,
    update_player,
)
from bedrock_server_manager.error import (
    OperationConflictError,
    ResourceNotFoundError,
    UserInputError,
)
from bedrock_server_manager.models import (
    AddPlayersManuallyRequest,
    AddServerBanRequest,
    AddToAllowlistRequest,
    AllowlistPlayerPayload,
    BanPlayerPayload,
    DeletePlayerCustomValueRequest,
    GetAllKnownPlayersRequest,
    GetAllowlistRequest,
    GetPermissionsRequest,
    GetPlayerCustomValueRequest,
    GetPlayerHistoryRequest,
    GetPlayerRequest,
    GetServerBansRequest,
    LinkPlayerUserRequest,
    PlayerPayload,
    PlayerPermissionPayload,
    RemovePlayersRequest,
    ScanAndUpdatePlayerDbRequest,
    SetPermissionsRequest,
    SetPlayerCustomValueRequest,
    UpdatePlayerRequest,
)
from bedrock_server_manager.state.models import RuntimePlayer


async def test_player_api_manual_pending_reconciliation_and_log_scan(
    app_context, real_bedrock_server
):
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(players=[])

    # Duplicate XUIDs, duplicate case-insensitive names, and blank fields are rejected
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Steve", xuid="1234"),
                PlayerPayload(name="SteveClone", xuid="1234"),
            ]
        )
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Steve"),
                PlayerPayload(name="steve"),
            ]
        )
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Steve", xuid="   ")])
    assert (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players == []

    # Manual players (including pending player without XUID) persist with alias/notes
    response = await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(
                    name="Steve", xuid="1234", alias="Stevie", notes="Founder"
                ),
                PlayerPayload(name="Alex", xuid="5678"),
                PlayerPayload(
                    name="PendingKid", alias="Sam", notes="Invited via Discord"
                ),
            ]
        ),
        app_context=app_context,
    )
    assert response.status == "success"
    assert response.applied == ["1234", "5678", "PendingKid"]
    assert response.skipped == []
    assert response.failed == {}

    # Re-submitting an unchanged player with a renamed player returns partial
    partial_response = await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Renamed", xuid="1234"),
                PlayerPayload(name="Alex", xuid="5678"),
            ]
        ),
        app_context=app_context,
    )
    assert partial_response.status == "partial"
    assert partial_response.applied == ["1234"]
    assert partial_response.skipped == ["5678"]

    # Re-submitting only unchanged players returns skipped
    skipped_response = await add_players_manually(
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Renamed", xuid="1234")]),
        app_context=app_context,
    )
    assert skipped_response.status == "skipped"
    assert skipped_response.applied == []
    assert skipped_response.skipped == ["1234"]

    await app_context.reload()
    known_response = await get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    by_name = {player.name: player for player in known_response.players}
    assert by_name["Renamed"].xuid == "1234"
    # Omitted alias/notes on update must preserve existing metadata
    assert by_name["Renamed"].alias == "Stevie"
    assert by_name["Renamed"].notes == "Founder"
    assert by_name["PendingKid"].xuid is None
    assert by_name["PendingKid"].alias == "Sam"
    assert by_name["PendingKid"].notes == "Invited via Discord"

    # Log scan reconciles pending row case-insensitively and preserves alias/notes
    Path(real_bedrock_server.paths.server_log_path).write_text(
        "[INFO] Player connected: Steve, xuid: 1234\n"
        "[INFO] Player connected: pendingkid, xuid: 9999\n"
    )
    scan_resp = await scan_and_update_player_db(
        ScanAndUpdatePlayerDbRequest(), app_context=app_context
    )
    assert scan_resp.details.scan_errors == []
    assert scan_resp.details.unique_players_submitted_for_saving == 2
    players = (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    by_xuid = {p.xuid: p for p in players}
    assert set(by_xuid.keys()) == {"1234", "5678", "9999"}
    assert by_xuid["9999"].name == "pendingkid"
    assert by_xuid["9999"].alias == "Sam"
    assert by_xuid["9999"].notes == "Invited via Discord"
    assert by_xuid["9999"].last_server == real_bedrock_server.server_name

    # Updating gamertag, XUID, alias, and notes by ID works
    target_id = by_xuid["9999"].id
    updated_resp = await update_player(
        UpdatePlayerRequest(
            player_id=target_id,
            name="UpdatedPlayer",
            xuid="2535412345678901",
            alias="Sammy",
            notes="Verified!",
        ),
        app_context=app_context,
    )
    assert updated_resp.player.id == target_id
    assert updated_resp.player.name == "UpdatedPlayer"
    assert updated_resp.player.xuid == "2535412345678901"
    assert updated_resp.player.alias == "Sammy"
    assert updated_resp.player.notes == "Verified!"

    # Conflicting gamertag (case-insensitive) or XUID raises OperationConflictError
    with pytest.raises(OperationConflictError):
        await update_player(
            UpdatePlayerRequest(
                player_id=target_id, name="renamed", xuid="2535412345678901"
            ),
            app_context=app_context,
        )
    with pytest.raises(OperationConflictError):
        await update_player(
            UpdatePlayerRequest(player_id=target_id, name="UniqueName", xuid="1234"),
            app_context=app_context,
        )
    with pytest.raises(ResourceNotFoundError):
        await update_player(
            UpdatePlayerRequest(player_id=999999, name="Missing", xuid="404404"),
            app_context=app_context,
        )

    # Batch add with conflicting gamertag reports conflict in failed instead of crashing
    conflict_batch = await add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="Renamed", xuid="777777")]
        ),
        app_context=app_context,
    )
    assert conflict_batch.status == "failed"
    assert conflict_batch.applied == []
    assert conflict_batch.failed["777777"].code == "conflict"

    # Batch remove deletes existing players by ID and skips missing IDs
    with pytest.raises(ValidationError):
        RemovePlayersRequest(player_ids=[])
    with pytest.raises(ValidationError):
        RemovePlayersRequest(player_ids=[1, 1])

    alex_id = by_xuid["5678"].id
    remove_resp = await remove_players(
        RemovePlayersRequest(player_ids=[alex_id, 999999]),
        app_context=app_context,
    )
    assert remove_resp.status == "partial"
    assert remove_resp.applied == [str(alex_id)]
    assert remove_resp.skipped == ["999999"]

    remaining = await get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert alex_id not in {p.id for p in remaining.players}


async def test_player_user_linking_custom_data_presence_and_access_aliases(
    app_context, real_bedrock_server, test_user
):
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(
                    name="BuilderOne",
                    xuid="2535400000000001",
                    alias="Jordan",
                    notes="Private mod note",
                ),
            ]
        ),
        app_context=app_context,
    )
    players = (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    player_id = players[0].id

    # Link and unlink BSM user account
    linked = await link_player_user(
        LinkPlayerUserRequest(player_id=player_id, user_id=test_user.id),
        app_context=app_context,
    )
    assert linked.player.user_id == test_user.id
    assert linked.player.linked_username == test_user.username

    with pytest.raises(ResourceNotFoundError):
        await link_player_user(
            LinkPlayerUserRequest(player_id=player_id, user_id=999999),
            app_context=app_context,
        )

    # Live presence + activity persistence (player + server last_player_activity_at)
    observed_at = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
    app_context.player_identity_writer.submit(
        "BuilderOne",
        "2535400000000001",
        server_name=real_bedrock_server.server_name,
        seen_at=observed_at,
    )
    await app_context.player_identity_writer.flush()

    app_context.state.runtime.update_server_runtime(
        real_bedrock_server.server_name,
        running=True,
        players_online=1,
        players=[RuntimePlayer(name="BuilderOne", xuid="2535400000000001")],
    )

    fetched = (
        await get_player(GetPlayerRequest(player_id=player_id), app_context=app_context)
    ).player
    assert fetched.is_online is True
    assert fetched.online_servers == [real_bedrock_server.server_name]
    assert fetched.last_server == real_bedrock_server.server_name
    assert fetched.first_seen_at == "2026-12-27T12:00:00+00:00"
    assert fetched.last_seen_at == "2026-12-27T12:00:00+00:00"

    summary = await real_bedrock_server.get_summary_info()
    assert summary.last_player_activity_at == "2026-12-27T12:00:00+00:00"

    # Plugin custom JSON data (nested dot-paths, size cap, delete)
    set_resp = await set_player_custom_value(
        SetPlayerCustomValueRequest(
            player_id=player_id, key="my_plugin.playtime_seconds", value=3600
        ),
        app_context=app_context,
    )
    assert set_resp.custom == {"my_plugin": {"playtime_seconds": 3600}}

    get_resp = await get_player_custom_value(
        GetPlayerCustomValueRequest(
            player_id=player_id, key="my_plugin.playtime_seconds"
        ),
        app_context=app_context,
    )
    assert get_resp.found is True
    assert get_resp.value == 3600

    with pytest.raises(UserInputError):
        await set_player_custom_value(
            SetPlayerCustomValueRequest(
                player_id=player_id, key="my_plugin.blob", value="x" * (17 * 1024)
            ),
            app_context=app_context,
        )

    del_resp = await delete_player_custom_value(
        DeletePlayerCustomValueRequest(
            player_id=player_id, key="my_plugin.playtime_seconds"
        ),
        app_context=app_context,
    )
    assert del_resp.deleted is True
    assert del_resp.custom == {"my_plugin": {}}

    # Allowlist onboarding with alias creates pending player and enriches GET with alias only
    await add_to_allowlist(
        AddToAllowlistRequest(
            server_name=real_bedrock_server.server_name,
            players=[
                AllowlistPlayerPayload(name="NewFriend", alias="Casey"),
                AllowlistPlayerPayload(name="BuilderOne", xuid="2535400000000001"),
            ],
        ),
        app_context=app_context,
    )
    allowlist_resp = await get_allowlist(
        GetAllowlistRequest(server_name=real_bedrock_server.server_name),
        app_context=app_context,
    )
    allowlist_by_name = {p.name: p for p in allowlist_resp.players}
    assert allowlist_by_name["NewFriend"].alias == "Casey"
    assert allowlist_by_name["BuilderOne"].alias == "Jordan"

    # Permissions & Bans GET enrich alias only
    await set_permissions(
        SetPermissionsRequest(
            server_name=real_bedrock_server.server_name,
            players=[
                PlayerPermissionPayload(
                    xuid="2535400000000001", name="BuilderOne", permission="operator"
                )
            ],
        ),
        app_context=app_context,
    )
    perms_resp = await get_permissions(
        GetPermissionsRequest(server_name=real_bedrock_server.server_name),
        app_context=app_context,
    )
    assert perms_resp.permissions[0].alias == "Jordan"

    await add_server_ban(
        AddServerBanRequest(
            server_name=real_bedrock_server.server_name,
            players=[
                BanPlayerPayload(
                    xuid="2535400000000001", name="BuilderOne", reason="Testing"
                )
            ],
        ),
        app_context=app_context,
    )
    bans_resp = await get_server_bans(
        GetServerBansRequest(server_name=real_bedrock_server.server_name),
        app_context=app_context,
    )
    assert bans_resp.bans[0].alias == "Jordan"

    # Unlink user
    unlinked = await link_player_user(
        LinkPlayerUserRequest(player_id=player_id, user_id=None),
        app_context=app_context,
    )
    assert unlinked.player.user_id is None
    assert unlinked.player.linked_username is None


async def test_player_reconciliation_merges_pending_row_on_gamertag_rename(app_context):
    # Existing verified player + separate pending row created for their upcoming new gamertag
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="OldTag", xuid="2535400000000099", alias="Alex"),
                PlayerPayload(name="NewTag", notes="Pending note before rename"),
            ]
        ),
        app_context=app_context,
    )
    # Player connects with existing XUID and new gamertag -> merges pending row without conflict
    app_context.player_identity_writer.submit(
        "NewTag", "2535400000000099", server_name="survival"
    )
    await app_context.player_identity_writer.flush()

    players = (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    assert len(players) == 1
    merged = players[0]
    assert merged.xuid == "2535400000000099"
    assert merged.name == "NewTag"
    assert merged.alias == "Alex"
    assert merged.notes == "Pending note before rename"
    assert merged.last_server == "survival"


async def test_plugin_base_player_custom_helpers(app_context):
    import logging

    from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api
    from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase

    class TrackerPlugin(PluginBase):
        version = "1.0.0"
        permissions = ["players:read", "players:manage"]

    plugin = TrackerPlugin(
        "tracker",
        create_app_api("tracker", app_context),
        logging.getLogger("test"),
    )
    app_context.plugin_manager.plugins.append(plugin)

    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="PluginTarget", xuid="2535400000000042")]
        ),
        app_context=app_context,
    )
    player_id = (
        (
            await get_all_known_players(
                GetAllKnownPlayersRequest(), app_context=app_context
            )
        )
        .players[0]
        .id
    )

    # Namespaced by default under plugin ID
    await plugin.set_player_custom_value(player_id, "playtime", 900)
    assert await plugin.get_player_custom_value(player_id, "playtime") == 900
    assert await plugin.get_player_custom_value(player_id, "missing", default=0) == 0

    # Shared key mode writes directly without plugin prefix
    await plugin.set_player_custom_value(player_id, "discord.id", "12345", shared=True)
    assert (
        await plugin.get_player_custom_value(player_id, "discord.id", shared=True)
        == "12345"
    )

    fetched = (
        await get_player(GetPlayerRequest(player_id=player_id), app_context=app_context)
    ).player
    assert fetched.custom == {
        "tracker": {"playtime": 900},
        "discord": {"id": "12345"},
    }

    await plugin.delete_player_custom_value(player_id, "playtime")
    assert await plugin.get_player_custom_value(player_id, "playtime") is None


async def test_player_session_history_tracks_sessions_and_playtime(app_context):
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="SessionHero", xuid="2535400000000777")]
        ),
        app_context=app_context,
    )
    player_id = (
        (
            await get_all_known_players(
                GetAllKnownPlayersRequest(), app_context=app_context
            )
        )
        .players[0]
        .id
    )

    t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(minutes=30)
    t2 = t0 + timedelta(hours=1)
    t3 = t0 + timedelta(hours=1, minutes=45)
    t4 = datetime.now(timezone.utc) - timedelta(minutes=5)

    writer = app_context.player_identity_writer
    # Session 1 on survival: 30m completed normally
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="survival",
        seen_at=t0,
        action="connected",
        reason="observed",
    )
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="survival",
        seen_at=t1,
        action="disconnected",
        reason="observed",
    )
    # Session 2 on creative: 45m closed by server_exit
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="creative",
        seen_at=t2,
        action="connected",
        reason="observed",
    )
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="creative",
        seen_at=t3,
        action="disconnected",
        reason="server_exit",
    )
    # Session 3 on survival: stale open session closed automatically by reconnect
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="survival",
        seen_at=t4 - timedelta(minutes=10),
        action="connected",
        reason="observed",
    )
    writer.submit(
        "SessionHero",
        "2535400000000777",
        server_name="survival",
        seen_at=t4,
        action="connected",
        reason="observed",
    )
    await writer.flush()

    history = await get_player_history(
        GetPlayerHistoryRequest(player_id=player_id, limit=50),
        app_context=app_context,
    )
    assert history.player_id == player_id
    assert history.total_sessions == 4
    assert len(history.sessions) == 4
    # Most recent session is active
    assert history.sessions[0].is_active is True
    assert history.sessions[0].server_name == "survival"
    assert history.sessions[0].disconnected_at is None
    assert history.sessions[0].duration_seconds >= 290

    # Stale session was closed by reconnect (10m = 600s)
    assert history.sessions[1].is_active is False
    assert history.sessions[1].disconnect_reason == "reconnected"
    assert history.sessions[1].duration_seconds == 600

    # Creative session was closed by server_exit (45m = 2700s)
    assert history.sessions[2].server_name == "creative"
    assert history.sessions[2].disconnect_reason == "server_exit"
    assert history.sessions[2].duration_seconds == 2700

    # First survival session (30m = 1800s)
    assert history.sessions[3].server_name == "survival"
    assert history.sessions[3].disconnect_reason == "observed"
    assert history.sessions[3].duration_seconds == 1800

    # Per-server aggregation sorted by total playtime desc
    per_server = {entry.server_name: entry for entry in history.per_server}
    assert set(per_server) == {"survival", "creative"}
    assert per_server["creative"].session_count == 1
    assert per_server["creative"].total_playtime_seconds == 2700
    assert per_server["survival"].session_count == 3
    assert per_server["survival"].total_playtime_seconds >= 1800 + 600 + 290

    # Limit parameter caps returned session list while keeping total_sessions accurate
    limited = await get_player_history(
        GetPlayerHistoryRequest(player_id=player_id, limit=2),
        app_context=app_context,
    )
    assert limited.total_sessions == 4
    assert len(limited.sessions) == 2

    # Missing player raises ResourceNotFoundError
    with pytest.raises(ResourceNotFoundError):
        await get_player_history(
            GetPlayerHistoryRequest(player_id=999999),
            app_context=app_context,
        )


async def test_pending_player_auto_populates_xuid_on_first_server_join(
    app_context, real_bedrock_server, tmp_path
):
    from unittest.mock import MagicMock

    from bedrock_server_manager.bedrock.server.runtime.owned_run import OwnedBDSRun

    # 1. Add a pending player without XUID (mixed casing)
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(
                    name="pendingjoiner",
                    alias="Sam",
                    notes="Added before first join",
                )
            ]
        ),
        app_context=app_context,
    )
    before = (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    assert len(before) == 1
    assert before[0].xuid is None
    pending_id = before[0].id

    # 2. Simulate the player joining a running BSM server via OwnedBDSRun stdout feed
    dummy_proc = MagicMock()
    dummy_proc.returncode = None
    dummy_proc.pid = 424242
    log_path = tmp_path / "bds_test.log"
    with open(log_path, "wb") as log_file:
        run = OwnedBDSRun(
            real_bedrock_server,
            dummy_proc,
            str(log_path),
            log_file,
            lambda _r: None,
        )
        real_bedrock_server.process._process = dummy_proc
        real_bedrock_server.process._run = run
        try:
            run.feed(
                b"[2026-12-27 12:00:00:000 INFO] "
                b"Player connected: PendingJoiner, xuid: 2535412345678999\n"
            )
            await app_context.player_identity_writer.flush()
        finally:
            real_bedrock_server.process._run = None
            real_bedrock_server.process._process = None

    after = (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    assert len(after) == 1
    reconciled = after[0]
    assert reconciled.id == pending_id
    assert reconciled.name == "PendingJoiner"
    assert reconciled.xuid == "2535412345678999"
    assert reconciled.alias == "Sam"
    assert reconciled.notes == "Added before first join"
    assert reconciled.last_server == real_bedrock_server.server_name
    assert reconciled.first_seen_at is not None

    # 3. Adding a player without XUID while they are already online infers their XUID immediately
    app_context.state.runtime.update_server_runtime(
        real_bedrock_server.server_name,
        running=True,
        players_online=1,
        players=[RuntimePlayer(name="AlreadyHere", xuid="2535412345678888")],
    )
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="alreadyhere", alias="Alex")]
        ),
        app_context=app_context,
    )
    all_players = {
        p.name: p
        for p in (
            await get_all_known_players(
                GetAllKnownPlayersRequest(), app_context=app_context
            )
        ).players
    }
    assert all_players["alreadyhere"].xuid == "2535412345678888"
    assert all_players["alreadyhere"].alias == "Alex"
    assert all_players["alreadyhere"].last_server == real_bedrock_server.server_name


async def test_stdout_gamertag_rename_updates_db_and_records_json_history(
    app_context, real_bedrock_server, tmp_path
):
    import json
    from unittest.mock import MagicMock

    from bedrock_server_manager.bedrock.server.runtime.owned_run import OwnedBDSRun

    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(
                    name="OriginalTag",
                    xuid="2535412345670001",
                    alias="Taylor",
                    notes="Longtime player",
                )
            ]
        ),
        app_context=app_context,
    )
    original_id = (
        (
            await get_all_known_players(
                GetAllKnownPlayersRequest(), app_context=app_context
            )
        )
        .players[0]
        .id
    )

    dummy_proc = MagicMock()
    dummy_proc.returncode = None
    dummy_proc.pid = 515151
    log_path = tmp_path / "bds_rename.log"
    with open(log_path, "wb") as log_file:
        run = OwnedBDSRun(
            real_bedrock_server,
            dummy_proc,
            str(log_path),
            log_file,
            lambda _r: None,
        )
        real_bedrock_server.process._process = dummy_proc
        real_bedrock_server.process._run = run
        try:
            # First rename detected in stdout
            run.feed(
                b"[2026-12-27 14:00:00:000 INFO] "
                b"Player connected: RenamedTagOne, xuid: 2535412345670001\n"
            )
            await app_context.player_identity_writer.flush()

            # Casing-only change updates DB name without polluting name history
            run.feed(
                b"[2026-12-27 14:05:00:000 INFO] "
                b"Player connected: renamedtagone, xuid: 2535412345670001\n"
            )
            await app_context.player_identity_writer.flush()

            # Second real rename detected in stdout
            run.feed(
                b"[2026-12-27 14:10:00:000 INFO] "
                b"Player connected: FinalGamertag, xuid: 2535412345670001\n"
            )
            await app_context.player_identity_writer.flush()
        finally:
            real_bedrock_server.process._run = None
            real_bedrock_server.process._process = None

    fetched = (
        await get_player(
            GetPlayerRequest(player_id=original_id), app_context=app_context
        )
    ).player
    assert fetched.name == "FinalGamertag"
    assert fetched.xuid == "2535412345670001"
    assert fetched.alias == "Taylor"
    assert fetched.notes == "Longtime player"

    # Verify separate JSON file on disk (not DB-backed)
    history_path = app_context.storage.player_name_history.path
    with open(history_path, "r", encoding="utf-8") as fh:
        raw_json = json.load(fh)
    assert "2535412345670001" in raw_json
    assert [e["name"] for e in raw_json["2535412345670001"]] == [
        "renamedtagone",
        "OriginalTag",
    ]
    assert [e["replaced_by"] for e in raw_json["2535412345670001"]] == [
        "FinalGamertag",
        "RenamedTagOne",
    ]

    # Verify exposed via get_player_history API
    history = await get_player_history(
        GetPlayerHistoryRequest(player_id=original_id), app_context=app_context
    )
    assert [e.name for e in history.name_history] == ["renamedtagone", "OriginalTag"]
    assert [e.replaced_by for e in history.name_history] == [
        "FinalGamertag",
        "RenamedTagOne",
    ]
