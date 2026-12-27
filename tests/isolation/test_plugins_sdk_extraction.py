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
    "plugins/host/generic_host.py",
)


def test_plugin_sdk_generic_base_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=PLUGIN_SDK_FILES,
        script=r"""
        import asyncio
        import logging
        from pydantic import BaseModel

        from vendored_app.plugins.host.generic_host import GenericPluginHost
        from vendored_app.plugins.sdk.decorators import scheduled_task
        from vendored_app.plugins.sdk.generic import GenericPluginBase

        class CustomHostAPI:
            def __init__(self, log: list[str]) -> None:
                self.log = log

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

        plugin = SamplePlugin("sample", CustomHostAPI([]), logging.getLogger("sample"))
        assert plugin.name == "Sample"
        assert plugin.api.greet("vendored") == "hello vendored"
        assert hasattr(plugin.on_ping, "_scheduled_task_configs")

        # Full GenericPluginHost discovery, dependency ordering, load, and reverse unload.
        plugins_dir = TMP_DIR / "ext_plugins"
        plugins_dir.mkdir()
        (plugins_dir / "alpha.py").write_text(
            "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
            "class AlphaPlugin(GenericPluginBase):\n"
            "    version = '1.0.0'\n"
            "    def on_load(self): self.api.log.append('load:alpha')\n"
            "    def on_unload(self): self.api.log.append('unload:alpha')\n",
            encoding="utf-8",
        )
        (plugins_dir / "beta.py").write_text(
            "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
            "class BetaPlugin(GenericPluginBase):\n"
            "    version = '1.0.0'\n"
            "    dependencies = ['alpha']\n"
            "    async def on_load(self): self.api.log.append('load:beta')\n"
            "    async def on_unload(self): self.api.log.append('unload:beta')\n",
            encoding="utf-8",
        )

        async def run_host() -> None:
            import sys

            events: list[str] = []
            host = GenericPluginHost(api_factory=lambda _name: CustomHostAPI(events))
            host2 = GenericPluginHost(api_factory=lambda _name: CustomHostAPI(events))
            # SA-24: independent host instances get distinct module namespaces.
            assert host.module_namespace != host2.module_namespace

            loaded = await host.load_all([plugins_dir])
            assert loaded == ["alpha", "beta"]
            assert events == ["load:alpha", "load:beta"]

            # SA-21: duplicate load_all() while loaded is rejected.
            try:
                await host.load_all([plugins_dir])
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected RuntimeError on duplicate load_all()")

            await host.unload_all()
            assert events == ["load:alpha", "load:beta", "unload:beta", "unload:alpha"]
            assert not host.plugins

            # SA-22: failed on_load() rolls back the failing plugin too and purges sys.modules.
            fail_dir = TMP_DIR / "fail_plugins"
            fail_dir.mkdir()
            (fail_dir / "alpha.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class AlphaPlugin(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    def on_load(self): self.api.log.append('load:alpha')\n"
                "    def on_unload(self): self.api.log.append('unload:alpha')\n",
                encoding="utf-8",
            )
            (fail_dir / "beta.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class BetaPlugin(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    dependencies = ['alpha']\n"
                "    def on_load(self):\n"
                "        self.api.log.append('load:beta')\n"
                "        raise RuntimeError('beta failed')\n"
                "    def on_unload(self): self.api.log.append('unload:beta')\n",
                encoding="utf-8",
            )
            fail_events: list[str] = []
            fail_host = GenericPluginHost(api_factory=lambda _n: CustomHostAPI(fail_events))
            try:
                await fail_host.load_all([fail_dir])
            except RuntimeError as exc:
                assert "beta failed" in str(exc)
            else:
                raise AssertionError("Expected beta failure")
            assert fail_events == ["load:alpha", "load:beta", "unload:beta", "unload:alpha"]
            assert not any(k.startswith(fail_host.module_namespace) for k in sys.modules)

            # SA-23: package plugin reload purges cached submodules.
            pkg_dir = TMP_DIR / "pkg_plugins"
            pkg = pkg_dir / "mypkg"
            pkg.mkdir(parents=True)
            (pkg / "helper.py").write_text("VALUE = 'first'\n", encoding="utf-8")
            (pkg / "__init__.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "from . import helper\n"
                "class PkgPlugin(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    def on_load(self): self.api.log.append(helper.VALUE)\n",
                encoding="utf-8",
            )
            pkg_events: list[str] = []
            pkg_host = GenericPluginHost(api_factory=lambda _n: CustomHostAPI(pkg_events))
            await pkg_host.load_all([pkg_dir])
            assert pkg_events == ["first"]
            await pkg_host.unload_all()
            (pkg / "helper.py").write_text("VALUE = 'second-reloaded'\n", encoding="utf-8")
            await pkg_host.load_all([pkg_dir])
            assert pkg_events == ["first", "second-reloaded"]
            await pkg_host.unload_all()

        asyncio.run(run_host())
        """,
    )
