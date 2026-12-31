"""Public API contracts validate input and keep runtime dependencies private."""

import importlib
import inspect
import json
import pkgutil

import pytest
from pydantic import ValidationError

from bedrock_server_manager import api
from bedrock_server_manager.api.contract import get_contract
from bedrock_server_manager.models import APIRequest, APIResponse
from bedrock_server_manager.models.settings import SetGlobalSettingRequest
from bedrock_server_manager.models.web import CreateWebUiServiceRequest
from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api


def operations():
    for info in pkgutil.iter_modules(api.__path__):
        if info.ispkg or info.name in {"errors", "contract"}:
            continue
        module = importlib.import_module(f"{api.__name__}.{info.name}")
        for name, operation in inspect.getmembers(module, inspect.isfunction):
            if (
                name.startswith("_")
                or name == "server_lifecycle_manager"
                or operation.__module__ != module.__name__
            ):
                continue
            yield f"{info.name}.{name}", operation


def test_every_data_operation_has_complete_serializable_contract():
    found = list(operations())
    assert found
    for name, operation in found:
        request, response = get_contract(operation)
        assert issubclass(request, APIRequest), name
        assert issubclass(response, APIResponse), name
        signature = inspect.signature(operation)
        if "app_context" in signature.parameters:
            assert (
                signature.parameters["app_context"].kind
                is inspect.Parameter.KEYWORD_ONLY
            )
        for model, mode in ((request, "validation"), (response, "serialization")):
            schema = model.model_json_schema(mode=mode)
            json.dumps(schema)
            assert schema["additionalProperties"] is False, name
            assert not (
                {"app_context", "plugin_name"} & model.model_fields.keys()
            ), name


def test_all_registered_data_apis_expose_version_two_contracts():
    api_instance = create_app_api("core", None, is_core=True)
    metadata = api_instance.list_available_apis(include_internal=True)
    assert metadata
    assert all(item["contract_version"] == 2 for item in metadata)
    assert all(item["request_schema"] and item["response_schema"] for item in metadata)
    assert not {
        "run_task",
        "server_lifecycle_manager",
        "websocket_register_data_provider",
        "websocket_unregister_data_provider",
    } & {item["name"] for item in metadata}
    json.dumps(
        [
            {key: value for key, value in item.items() if key.endswith("schema")}
            for item in metadata
        ]
    )


def test_get_contract_rejects_operations_without_request_model():
    async def legacy_like(name: str) -> dict[str, str]:
        return {"name": name}

    with pytest.raises(TypeError, match="needs a request model"):
        get_contract(legacy_like)


async def test_unknown_fields_fail_before_runtime_access():
    """Validate every API's input without constructing runtime dependencies."""

    class UnavailableRuntime:
        def __getattr__(self, name):
            raise AssertionError(f"Input validation accessed runtime attribute {name}")

    failures = []
    for operation_name, operation in operations():
        runtime = (
            {"app_context": UnavailableRuntime()}
            if "app_context" in inspect.signature(operation).parameters
            else {}
        )
        if "plugin_name" in inspect.signature(operation).parameters:
            runtime["plugin_name"] = "test_plugin"
        try:
            result = operation({"unexpected_field": True}, **runtime)
            if inspect.isawaitable(result):
                await result
        except ValidationError:
            continue
        except Exception as error:
            failures.append(f"{operation_name}: {type(error).__name__}: {error}")
        else:
            failures.append(f"{operation_name}: unknown field was accepted")
    assert not failures, "\n".join(failures)


def test_json_contracts_and_defaults_validation():
    from bedrock_server_manager.models import UpdateServerPlayerStatsRequest
    from bedrock_server_manager.models.common import PlayerScanDetails, ServerSummary
    from bedrock_server_manager.models.settings import GetGlobalSettingResponse

    with pytest.raises(ValidationError):
        SetGlobalSettingRequest(key="runtime", value=lambda: None)
    with pytest.raises(ValidationError):
        SetGlobalSettingRequest(key="runtime", value=object())

    for value in (float("nan"), float("inf"), float("-inf")):
        for nested in (False, True):
            payload = {"items": [value]} if nested else value
            for model, data in (
                (SetGlobalSettingRequest, {"key": "example", "value": payload}),
                (GetGlobalSettingResponse, {"value": payload}),
            ):
                with pytest.raises(ValidationError):
                    model.model_validate(data)

    for base in (APIRequest, APIResponse):

        class InvalidDefault(base):  # type: ignore[valid-type, misc]
            count: int = "1"  # type: ignore[assignment]

        with pytest.raises(ValidationError):
            InvalidDefault()

    for bad_count in (True, "3", -1):
        with pytest.raises(ValidationError):
            UpdateServerPlayerStatsRequest.model_validate(
                {"server_name": "example", "player_count": bad_count, "players": []}
            )

    for count in (0, 2):
        with pytest.raises(ValidationError):
            ServerSummary(
                name="example",
                status="RUNNING",
                version="1",
                player_count=count,
                players=[{"name": "Alex", "xuid": "1"}],
            )

    for counts in ((0, 1, 0), (1, 1, 2)):
        with pytest.raises(ValidationError):
            PlayerScanDetails(
                total_entries_in_logs=counts[0],
                unique_players_submitted_for_saving=counts[1],
                actually_saved_or_updated_in_db=counts[2],
            )


def test_json_contract_round_trip_preserves_scalar_types():
    payload = {"items": [None, True, 1, 1.5, "1", {"nested": False}]}
    request = SetGlobalSettingRequest(key="example", value=payload)
    restored = SetGlobalSettingRequest.model_validate_json(request.model_dump_json())
    assert restored == request
    assert type(restored.value["items"][1]) is bool
    assert type(restored.value["items"][2]) is int


def test_service_password_never_serializes():
    request = CreateWebUiServiceRequest.model_validate({"password": "private-password"})
    assert request.password.get_secret_value() == "private-password"
    assert "private-password" not in repr(request)
    assert "password" not in request.model_dump(mode="json")


async def test_runtime_task_preserves_positional_arguments_and_trusted_context(
    app_context, wait_for_task
):
    api_instance = create_app_api("trusted", app_context)

    def task(value):
        return value

    task_id = await api_instance.runtime.run_task(task, 42, username="admin")
    snapshot = await wait_for_task(app_context, task_id)
    assert snapshot.result == 42
    assert app_context.task_manager._plugin_owners[task_id] == "trusted"
    with pytest.raises(TypeError, match="injected"):
        await api_instance.runtime.run_task(task, app_context=app_context)
    with pytest.raises(TypeError, match="injected"):
        await api_instance.runtime.run_task(task, plugin_name="other")
    with pytest.raises(TypeError, match="injected"):
        await api_instance.runtime.run_task(task, _plugin_owner="other")


async def test_runtime_provider_registration_and_unload(app_context, plugin_factory):
    plugin = await plugin_factory(
        "provider",
        """
from bedrock_server_manager import PluginBase, data_provider
class Provider(PluginBase):
    version = '1.0'
    @data_provider("topic")
    def provider(self):
        return 42
""",
    )
    record = app_context.connection_manager.data_providers["topic"]
    assert record.handler == plugin.provider
    assert record.plugin_name == "provider"
    await app_context.plugin_manager.unload_plugin_by_name("provider")
    assert "topic" not in app_context.connection_manager.data_providers


def test_success_data_requirements_are_reflected_in_schema():
    from bedrock_server_manager.models import ExportWorldResponse

    assert (
        ExportWorldResponse(
            server_name="example", status="skipped", message="Busy"
        ).export_file
        is None
    )
    with pytest.raises(ValidationError):
        ExportWorldResponse(server_name="example", status="success", message="Exported")
    schema = ExportWorldResponse.model_json_schema(mode="serialization")
    assert schema["allOf"][0]["then"]["required"] == ["export_file"]


async def test_plugin_target_event_retains_listener_fields_and_identity(
    app_context, plugin_factory
):
    from bedrock_server_manager.api.plugins import set_plugin_status
    from bedrock_server_manager.models import SetPluginStatusRequest

    plugin = await plugin_factory(
        "observer",
        "from bedrock_server_manager import PluginBase\nclass Observer(PluginBase):\n    version = '1.0'\n",
    )
    received = []

    async def listener(**kwargs):
        received.append(kwargs)

    plugin.api.events.listen("before_set_plugin_status", listener)
    await set_plugin_status(
        SetPluginStatusRequest(target_plugin_name="observer", enabled=False),
        app_context=app_context,
    )
    assert received[0]["plugin_name"] == "observer"
    assert received[0]["enabled"] is False
    assert "target_plugin_name" not in received[0]
    assert app_context.events.registry.definition(
        "before_set_plugin_status"
    ).identity_keys == ("plugin_name", "enabled")
