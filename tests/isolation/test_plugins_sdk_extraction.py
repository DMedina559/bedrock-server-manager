"""Drag-and-drop extraction test for the generic Plugin SDK (GenericPluginBase)."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

PLUGIN_SDK_FILES = (
    "plugins/sdk/generic.py",
    "plugins/sdk/decorators.py",
    "plugins/sdk/settings.py",
    "plugins/sdk/subscription.py",
    "plugins/sdk/task_loop.py",
)


def test_plugin_sdk_generic_base_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=PLUGIN_SDK_FILES,
        script="""
        import logging
        from pydantic import BaseModel

        from vendored_app.plugins.sdk.decorators import scheduled_task
        from vendored_app.plugins.sdk.generic import GenericPluginBase

        class CustomHostAPI:
            def greet(self, who: str) -> str:
                return f"hello {who}"

        class MySettings(BaseModel):
            enabled: bool = True

        class SamplePlugin(GenericPluginBase[CustomHostAPI]):
            name = "Sample"
            version = "1.2.3"
            settings_model = MySettings

            @scheduled_task("ping")
            async def on_ping(self) -> str:
                return self.api.greet("world")

        plugin = SamplePlugin("sample", CustomHostAPI(), logging.getLogger("sample"))
        assert plugin.name == "Sample"
        assert plugin.api.greet("vendored") == "hello vendored"
        assert hasattr(plugin.on_ping, "_scheduled_task_configs")
        """,
    )
