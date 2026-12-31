"""Standalone suites embedding BSM subsystems into non-BSM synthetic host apps."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click
import fastapi
from bsm_test_utils.host_apps import (
    SyntheticAppPaths,
    SyntheticCLIHost,
    SyntheticFastAPIHost,
    SyntheticWorkerHost,
)
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select

from bedrock_server_manager.credentials import generate_secret
from bedrock_server_manager.db.database import Database
from bedrock_server_manager.db.models import Setting
from bedrock_server_manager.db.storage import Storage
from bedrock_server_manager.events.bus import EventBus


async def test_synthetic_worker_host_embeds_events_and_storage(
    synthetic_worker_host: SyntheticWorkerHost,
    db: Database,
    storage: Storage,
) -> None:
    """Embed EventBus + Storage in a non-BSM worker host with clean shutdown."""
    bus = EventBus()
    received: list[str] = []

    async def _on_ping(msg: str) -> None:
        received.append(msg)

    bus.subscribe("host.ping", _on_ping)
    synthetic_worker_host.register_service("bus", bus)
    synthetic_worker_host.register_service("storage", storage)

    async def _idle_loop() -> None:
        await asyncio.sleep(30)

    async with synthetic_worker_host as host:
        assert host.started
        host.spawn(_idle_loop(), name="subsystem-worker")
        await bus.emit("host.ping", {"msg": "hello"})
        async with db.session_manager() as session:
            session.add(Setting(key="custom.flag", value="enabled"))
            await session.commit()
        async with db.session_manager() as session:
            row = (
                await session.execute(
                    select(Setting).where(Setting.key == "custom.flag")
                )
            ).scalar_one()
        assert row.value == "enabled"

    assert not synthetic_worker_host.started
    assert received == ["hello"]


async def test_synthetic_fastapi_host_embeds_db_and_events(
    tmp_path: Path,
    db: Database,
    storage: Storage,
) -> None:
    """Embed Database + Storage + EventBus into an unrelated FastAPI host app."""
    paths = SyntheticAppPaths.create(tmp_path, name="fastapi_host")
    bus = EventBus()
    router = fastapi.APIRouter()

    @router.get("/subsystem/health")
    async def _health() -> dict[str, object]:
        ok = await db.check_health()
        return {"db_ok": ok, "data_dir": paths.data_dir.name}

    @router.post("/subsystem/settings/{key}")
    async def _set_setting(key: str, value: str) -> dict[str, str]:
        async with db.session_manager() as session:
            session.add(Setting(key=key, value=value))
            await session.commit()
        async with db.session_manager() as session:
            row = (
                await session.execute(select(Setting).where(Setting.key == key))
            ).scalar_one()
        await bus.emit("setting.updated", {"key": key})
        return {"key": key, "value": str(row.value)}

    host = SyntheticFastAPIHost(paths, routers=[router])
    transport = ASGITransport(app=host.app)
    async with AsyncClient(transport=transport, base_url="http://synthetic") as client:
        res = await client.get("/subsystem/health")
        assert res.status_code == 200
        assert res.json() == {"db_ok": True, "data_dir": "data"}

        res2 = await client.post("/subsystem/settings/theme", params={"value": "dark"})
        assert res2.status_code == 200
        assert res2.json() == {"key": "theme", "value": "dark"}


def test_synthetic_cli_host_embeds_credentials_generator(tmp_path: Path) -> None:
    """Embed the credentials subsystem into a minimal non-BSM Click CLI."""
    paths = SyntheticAppPaths.create(tmp_path, name="cli_host")
    cli_host = SyntheticCLIHost(paths)

    @click.command("gen-token")
    @click.option("--prefix", default="tok_")
    def _gen_token(prefix: str) -> None:
        click.echo(generate_secret("urlsafe", nbytes=24, prefix=prefix))

    cli_host.add_command(_gen_token)
    result = cli_host.invoke(["gen-token", "--prefix", "app_"])
    assert result.exit_code == 0
    assert result.output.strip().startswith("app_")
