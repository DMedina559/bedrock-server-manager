"""Router tests for storage maintenance permissions and step-up authentication."""

from __future__ import annotations

from pathlib import Path

from httpx2 import AsyncClient

from bedrock_server_manager.context import AppContext
from tests.bsm.web.helpers import expire_recent_auth


async def test_purge_plugin_data_requires_step_up_for_all_actual_purges(
    admin_auth_client: AsyncClient,
    auth_client: AsyncClient,
    app_context: AppContext,
) -> None:
    orphan_dir = Path(app_context.config_dir) / "plugins" / "orphan_route_mod"
    orphan_dir.mkdir(parents=True, exist_ok=True)
    (orphan_dir / "data.bin").write_bytes(b"x" * 120)

    # Non-admin user is forbidden even for preview
    unpriv = await auth_client.delete(
        "/api/v1/storage/plugins/orphan_route_mod/data", params={"dry_run": "true"}
    )
    assert unpriv.status_code == 403

    # Admin can preview even after recent-auth expires
    await expire_recent_auth(app_context)
    preview = await admin_auth_client.delete(
        "/api/v1/storage/plugins/orphan_route_mod/data", params={"dry_run": "true"}
    )
    assert preview.status_code == 200
    assert preview.json()["reclaimed_bytes"] == 120
    assert orphan_dir.exists()

    # Actual purge requires recent interactive auth even for orphaned plugins
    blocked = await admin_auth_client.delete(
        "/api/v1/storage/plugins/orphan_route_mod/data", params={"dry_run": "false"}
    )
    assert blocked.status_code == 403
    assert orphan_dir.exists()
