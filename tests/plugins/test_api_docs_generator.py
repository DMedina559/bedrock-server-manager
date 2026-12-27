"""Generated plugin docs reflect live request/response schema contracts."""

import importlib.util
from pathlib import Path

from bedrock_server_manager.plugins.bridge.api_bridge import create_app_api


def _load_formatter():
    path = Path(__file__).parents[2] / "scripts" / "generate_plugin_docs.py"
    spec = importlib.util.spec_from_file_location("generate_plugin_docs", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PluginDocsFormatter()


PING_PLUGIN_SOURCE = '''"""Publish an owned, typed event after a successful server start."""

from pydantic import BaseModel, ConfigDict

from bedrock_server_manager import PluginBase, app_event
from bedrock_server_manager.models import StartServerResponse


class PingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_name: str


class PingPlugin(PluginBase):
    version = "2.1.0"
    permissions = []

    @app_event("on_load")
    async def loaded(self, **kwargs):
        self.api.events.define("ping_plugin:ping", PingPayload)

    @app_event("after_server_start")
    async def send_ping_event(
        self, server_name: str, result: StartServerResponse, **kwargs
    ):
        if result.status == "success":
            await self.api.events.emit("ping_plugin:ping", server_name=server_name)
'''

PONG_PLUGIN_SOURCE = '''"""Listen for the ping example's typed event."""

from bedrock_server_manager import PluginBase, app_event


class PongPlugin(PluginBase):
    version = "2.1.0"
    permissions = []
    dependencies = ["ping_plugin"]

    @app_event("ping_plugin:ping")
    async def received(self, server_name: str, **kwargs):
        self.logger.info(
            "Received ping for %s from %s",
            server_name,
            kwargs.get("_triggering_plugin", "unknown"),
        )
'''


def test_generated_docs_include_lifecycle_contract_and_usable_example():
    generator = _load_formatter()
    api = create_app_api("documentation", None)
    contracts = [
        item for item in api.list_available_apis() if item["name"] == "start_server"
    ]
    markdown = generator._format_api_markdown(contracts)
    assert "from bedrock_server_manager.models import StartServerRequest" in markdown
    assert "request = StartServerRequest(server_name='example')" in markdown
    assert "await self.api.server.start(request)" in markdown
    assert "StartServerResponse" in markdown
    assert '"additionalProperties": false' in markdown
    assert '"already_running"' in markdown
    assert "Transport error schema" in markdown
    assert "APICancelledError" in markdown
    events = {item["name"]: item for item in generator._scan_codebase_for_events()}
    assert [field["name"] for field in events["before_server_start"]["parameters"]] == [
        "request",
        "server_name",
    ]
    assert events["after_server_start"]["parameters"][-1] == {
        "name": "result",
        "type_obj": "StartServerResponse",
    }

    assert "before_server_status_change" in events
    assert events["before_server_status_change"]["identity_keys"] == (
        "server_name",
        "status",
    )
    assert (
        events["after_server_status_change"]["parameters"][-1]["type_obj"]
        == "StatusResult"
    )

    allowlist = events["before_allowlist_change"]
    fields = {field["name"]: field for field in allowlist["parameters"]}
    assert "players" in fields
    assert "AddToAllowlistRequest" in fields["request"]["type_obj"]
    assert "RemoveFromAllowlistRequest" in fields["request"]["type_obj"]
    assert "players" in generator._format_event_markdown([allowlist])


async def test_ping_pong_examples_use_typed_owned_events(plugin_factory, caplog):
    import logging

    from bedrock_server_manager.models import StartServerResponse

    ping = await plugin_factory("ping_plugin", PING_PLUGIN_SOURCE)
    await plugin_factory("pong_plugin", PONG_PLUGIN_SOURCE)
    with caplog.at_level(logging.INFO):
        await ping.send_ping_event(
            "example",
            StartServerResponse(
                server_name="example",
                status="success",
                outcome="started",
                message="Started",
            ),
        )
    assert "Received ping for example" in caplog.text


def test_type_labels_ignore_validation_repr_and_normalize_union_syntax():
    from typing import Annotated, Optional, Union

    from pydantic import Field

    generator = _load_formatter()
    for metadata in (Field(min_length=1), Field(min_length=2, strict=True)):
        assert (
            generator._format_type_hint(list[Annotated[str, metadata]]) == "list[str]"
        )
    for annotation in (Optional[str], str | None):
        assert generator._format_type_hint(annotation) == "str | None"
    assert generator._format_type_hint(Union[int, str]) == generator._format_type_hint(
        int | str
    )


def test_reference_bundle_deduplicates_models_and_cleans_only_generated_pages(tmp_path):
    """Exported navigation and schemas remain deterministic and self-contained."""
    import ast
    import json
    import re

    generator = _load_formatter()
    operations = create_app_api("documentation", None).list_available_apis()
    references = generator.format_reference_files(operations)
    assert references == generator.format_reference_files(list(reversed(operations)))
    for example in re.findall(
        r"```python\n(.*?)\n```", references["plugin_events.md"], re.S
    ):
        ast.parse(example)
    assert "on_load" in references["plugin_events.md"]
    model_text = references["api/models.md"]
    headings = re.findall(r"^## (.+)$", model_text, re.M)
    assert len(headings) == len(set(headings))
    for name, content in references.items():
        if name.startswith("api/") and name != "api/models.md":
            for target in re.findall(r"\]\(models.md#([^)]+)\)", content):
                assert target in {heading.lower() for heading in headings}
            assert '"$defs"' not in content
    schemas = dict(
        zip(
            headings,
            [
                json.loads(block)
                for block in re.findall(r"```json\n(.*?)\n```", model_text, re.S)
            ],
            strict=True,
        )
    )
    for schema in schemas.values():
        for target in re.findall(r'"\$ref": "#\/$defs\/([^\"]+)"', json.dumps(schema)):
            assert target in schemas
    (tmp_path / "api").mkdir()
    (tmp_path / "api/obsolete.md").write_text("old")
    (tmp_path / "notes.md").write_text("keep")
    generator.write_reference_files(tmp_path, references)
    assert not (tmp_path / "api/obsolete.md").exists()
    assert (tmp_path / "notes.md").read_text() == "keep"
    for name, content in references.items():
        assert (tmp_path / name).read_text() == content
