import asyncio
import re

import pytest
from fastapi import Request
from pydantic import BaseModel

from bedrock_server_manager.web.app import _get_core_routes, create_web_app


def test_create_web_app_initialization(app_context):
    app = create_web_app(app_context)
    assert app.title == "Bedrock Server Manager"
    assert app.state.app_context is app_context
    assert app.openapi_url is None
    assert callable(app.state.get_version_openapi)


def test_core_route_cache_returns_independent_lists():
    first = _get_core_routes()
    second = _get_core_routes()
    assert first == second
    assert first is not second
    first.clear()
    assert _get_core_routes() == second


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/", 307),
        ("/docs", 200),
        ("/api/v1/users", 404),
        ("/app/assets/missing.js", 404),
    ],
)
async def test_setup_middleware_with_actual_empty_database(
    unauth_client, path, expected
):
    response = await unauth_client.get(path, follow_redirects=False)
    assert response.status_code == expected
    if expected == 307:
        assert response.headers["location"].endswith("/app")


async def test_authenticated_request_populates_user_state(
    test_app, auth_client, test_user
):
    @test_app.get("/test-middleware-user")
    async def get_user(request: Request):
        return {"username": request.state.current_user.username}

    response = await auth_client.get("/test-middleware-user")
    assert response.json()["username"] == test_user.username


async def test_lifespan_owns_monitors_on_the_application_loop(app_context):
    app = create_web_app(app_context)
    async with app.router.lifespan_context(app):
        assert app_context.loop is asyncio.get_running_loop()
        resource_task = app_context.resource_monitor._task
        process_task = app_context.bedrock_process_manager.monitoring_task
        assert resource_task is not None and not resource_task.done()
        assert process_task is not None and not process_task.done()
        assert app_context.log_streamer._task is not None
    assert resource_task.done()
    assert process_task.done()


async def test_validation_errors_have_safe_envelopes(test_app, auth_client):
    class Output(BaseModel):
        value: int

    @test_app.get("/api/v1/test-input")
    async def input_route(value: int):
        return {"value": value}

    @test_app.get("/api/v1/test-output", response_model=Output)
    async def output_route():
        return {"value": "private-invalid-value"}

    response = await auth_client.get("/api/v1/test-input?value=invalid")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    response = await auth_client.get("/api/v1/test-output")
    assert response.status_code == 500
    assert "private-invalid-value" not in response.text


async def test_failed_plugin_load_is_isolated_from_application_startup(app_context):
    plugin = app_context.plugin_manager.plugin_dirs[0] / "broken.py"
    plugin.write_text("""from bedrock_server_manager import PluginBase
class Broken(PluginBase):
    version = "1.0"
    async def on_load(self):
        raise RuntimeError("startup failed")
""")
    manager = app_context.plugin_manager
    await app_context.plugin_service.register_or_update_plugin("broken", enabled=True)
    app = create_web_app(app_context)
    async with app.router.lifespan_context(app):
        assert manager.get_plugin_status("broken") == "ERROR"
        assert not manager.plugins
    assert app_context.bedrock_process_manager.monitoring_task.done()


async def test_partial_startup_failure_drains_started_components(
    app_context, monkeypatch
):
    def fail_resource_start():
        raise RuntimeError("resource monitor startup failed")

    monkeypatch.setattr(app_context.resource_monitor, "start", fail_resource_start)
    app = create_web_app(app_context)
    with pytest.raises(RuntimeError, match="resource monitor startup failed"):
        async with app.router.lifespan_context(app):
            pytest.fail("Startup must propagate the failure")
    task = app_context.bedrock_process_manager.monitoring_task
    assert task is not None and task.done()
    assert not app_context.task_manager.futures
    assert not app_context.connection_manager.active_connections


def test_core_openapi_routes_have_explicit_unique_ids_and_one_documented_group(
    core_openapi_schema,
):
    schema = core_openapi_schema
    groups = {tag["name"] for tag in schema["tags"]}
    ids = set()
    for path, methods in schema["paths"].items():
        for operation in methods.values():
            op_id = operation.get("operationId")
            assert op_id, path
            assert re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", op_id), op_id
            assert op_id not in ids, op_id
            ids.add(op_id)
            tags = operation.get("tags", [])
            assert len(tags) == 1, path
            assert tags[0] in groups, path
    assert (
        schema["paths"]["/api/v1/metrics"]["get"]["operationId"]
        == "get_application_metrics"
    )
    assert (
        schema["paths"]["/api/v1/health"]["get"]["operationId"]
        == "get_application_health"
    )


def test_create_app_factory_sync_and_export(tmp_path, monkeypatch):
    from bedrock_server_manager.config import bcm_config
    from bedrock_server_manager.web import create_app as exported_create_app
    from bedrock_server_manager.web.app import create_app

    assert exported_create_app is create_app
    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    monkeypatch.setattr(bcm_config, "_custom_config_dir", str(config_dir))
    monkeypatch.setattr(bcm_config, "_custom_data_dir", str(data_dir))
    monkeypatch.setattr(
        bcm_config, "_custom_db_url", f"sqlite:///{tmp_path / 'factory.db'}"
    )

    app = create_app(configure_logging=False)
    assert app.title == "Bedrock Server Manager"
    assert app.state.app_context.state_loaded is True
    assert app.state.web_runtime is None
    asyncio.run(app.state.app_context.db.shutdown())


async def test_create_app_factory_inside_running_event_loop(tmp_path, monkeypatch):
    """Uvicorn --factory invokes create_app() while an asyncio loop is already running."""
    from bedrock_server_manager.config import bcm_config
    from bedrock_server_manager.web.app import create_app

    config_dir = tmp_path / "cfg_async"
    data_dir = tmp_path / "data_async"
    monkeypatch.setattr(bcm_config, "_custom_config_dir", str(config_dir))
    monkeypatch.setattr(bcm_config, "_custom_data_dir", str(data_dir))
    monkeypatch.setattr(
        bcm_config, "_custom_db_url", f"sqlite:///{tmp_path / 'factory_async.db'}"
    )

    app = create_app(configure_logging=False)
    async with app.router.lifespan_context(app):
        assert app.state.app_context.is_ready is True
