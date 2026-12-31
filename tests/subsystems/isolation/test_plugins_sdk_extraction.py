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

            # SA-23 & SA-28: package reload purges submodules AND stale bytecode even with unchanged size & mtime.
            import os

            pkg_dir = TMP_DIR / "pkg_plugins"
            pkg = pkg_dir / "mypkg"
            pkg.mkdir(parents=True)
            helper_file = pkg / "helper.py"
            helper_file.write_text("VALUE = 'first'\n", encoding="utf-8")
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
            orig_stat = helper_file.stat()
            await pkg_host.unload_all()
            # Same byte length ('first' -> 'other') AND identical mtime!
            helper_file.write_text("VALUE = 'other'\n", encoding="utf-8")
            os.utime(helper_file, (orig_stat.st_atime, orig_stat.st_mtime))
            await pkg_host.load_all([pkg_dir])
            assert pkg_events == ["first", "other"]
            await pkg_host.unload_all()

            # SA-27: cancelled unload_all() retains ownership as pending_cleanup and retries cleanly.
            cancel_dir = TMP_DIR / "cancel_plugins"
            cancel_dir.mkdir()
            unload_started = asyncio.Event()
            unload_allow = asyncio.Event()
            cancel_events: list[str] = []

            class CancelAPI:
                def __init__(self) -> None:
                    self.started = unload_started
                    self.allow = unload_allow
                    self.log = cancel_events

            (cancel_dir / "alpha.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class Alpha(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    def on_unload(self): self.api.log.append('unload:alpha')\n",
                encoding="utf-8",
            )
            (cancel_dir / "beta.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class Beta(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    dependencies = ['alpha']\n"
                "    async def on_unload(self):\n"
                "        self.api.started.set()\n"
                "        await self.api.allow.wait()\n"
                "        self.api.log.append('unload:beta')\n",
                encoding="utf-8",
            )
            cancel_host = GenericPluginHost(api_factory=lambda _n: CancelAPI())
            await cancel_host.load_all([cancel_dir])
            unload_task = asyncio.create_task(cancel_host.unload_all())
            await unload_started.wait()
            unload_task.cancel()
            try:
                await unload_task
            except asyncio.CancelledError:
                pass
            assert cancel_host.pending_cleanup == ("beta",)
            assert "beta" in cancel_host.plugins and "alpha" in cancel_host.plugins
            unload_allow.set()
            await cancel_host.unload_all()
            assert cancel_events == ["unload:beta", "unload:alpha"]
            assert not cancel_host.plugins and not cancel_host.pending_cleanup

            # SA-29: explicit duplicate module_namespace is rejected.
            ns_host_a = GenericPluginHost(
                api_factory=lambda _n: CustomHostAPI([]),
                module_namespace="shared_custom_ns",
            )
            try:
                GenericPluginHost(
                    api_factory=lambda _n: CustomHostAPI([]),
                    module_namespace="shared_custom_ns",
                )
            except ValueError:
                pass
            else:
                raise AssertionError("Expected ValueError on colliding module_namespace")
            ns_host_a.close()
            assert ns_host_a.closed is True
            # Closed host must reject further loading/unloading so it cannot
            # interfere with a subsequent host claiming the same namespace.
            ns_host_b = GenericPluginHost(
                api_factory=lambda _n: CustomHostAPI([]),
                module_namespace="shared_custom_ns",
            )
            await ns_host_b.load_all([plugins_dir])
            try:
                await ns_host_a.load_all([plugins_dir])
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected RuntimeError when loading on a closed host")
            try:
                await ns_host_a.unload_all()
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected RuntimeError when unloading on a closed host")
            assert f"{ns_host_b.module_namespace}.alpha" in sys.modules
            await ns_host_b.unload_all()
            ns_host_b.close()

            # Failed dependent cleanup must stop teardown so its dependencies remain
            # loaded and available for retry.
            retry_dir = TMP_DIR / "retry_dep_plugins"
            retry_dir.mkdir()
            retry_state = {"fail_once": True, "alpha_active": False, "log": []}

            class RetryAPI:
                def __init__(self) -> None:
                    self.state = retry_state

            (retry_dir / "alpha.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class Alpha(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    def on_load(self): self.api.state['alpha_active'] = True\n"
                "    def on_unload(self):\n"
                "        self.api.state['alpha_active'] = False\n"
                "        self.api.state['log'].append('unload:alpha')\n",
                encoding="utf-8",
            )
            (retry_dir / "beta.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class Beta(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    dependencies = ['alpha']\n"
                "    def on_unload(self):\n"
                "        assert self.api.state['alpha_active'], 'alpha unloaded prematurely'\n"
                "        if self.api.state['fail_once']:\n"
                "            self.api.state['fail_once'] = False\n"
                "            raise RuntimeError('transient cleanup failure')\n"
                "        self.api.state['log'].append('unload:beta')\n",
                encoding="utf-8",
            )
            retry_host = GenericPluginHost(api_factory=lambda _n: RetryAPI())
            await retry_host.load_all([retry_dir])
            try:
                await retry_host.unload_all()
            except RuntimeError as exc:
                assert "transient cleanup failure" in str(exc)
            else:
                raise AssertionError("Expected RuntimeError on first beta unload")
            # alpha must still be loaded while beta is pending_cleanup.
            assert retry_state["alpha_active"] is True
            assert retry_host.pending_cleanup == ("beta",)
            assert "alpha" in retry_host.plugins and "beta" in retry_host.plugins
            # Retrying unload_all() succeeds because alpha is still active.
            await retry_host.unload_all()
            assert retry_state["alpha_active"] is False
            assert retry_state["log"] == ["unload:beta", "unload:alpha"]
            assert not retry_host.plugins and not retry_host.pending_cleanup
            retry_host.close()

            # Standalone GenericPluginLoader.close() purges imported modules so the
            # namespace can be reclaimed immediately.
            from vendored_app.plugins.host.generic_host import GenericPluginLoader

            loader_a = GenericPluginLoader(module_namespace="loader_reclaim_test")
            loader_a.load_plugin_class("alpha", plugins_dir / "alpha.py")
            assert "loader_reclaim_test" in sys.modules
            assert "loader_reclaim_test.alpha" in sys.modules
            loader_a.close()
            assert "loader_reclaim_test" not in sys.modules
            assert "loader_reclaim_test.alpha" not in sys.modules
            loader_b = GenericPluginLoader(module_namespace="loader_reclaim_test")
            loader_b.load_plugin_class("alpha", plugins_dir / "alpha.py")
            for closed_call in (
                lambda: loader_a.purge_all_modules(),
                lambda: loader_a.purge_plugin_modules("alpha"),
            ):
                try:
                    closed_call()
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("Expected RuntimeError purging on closed loader")
            assert "loader_reclaim_test.alpha" in sys.modules
            loader_b.close()

        asyncio.run(run_host())
        """,
    )


def test_sync_hook_timeout_retains_plugin_until_worker_finishes(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=PLUGIN_SDK_FILES,
        script=r"""
        import asyncio
        import threading
        from vendored_app.plugins.host.generic_host import GenericPluginHost

        class API:
            release = threading.Event()
            finished = threading.Event()

        async def main():
            folder = TMP_DIR / "plugins"
            folder.mkdir()
            (folder / "slow.py").write_text(
                "from vendored_app.plugins.sdk.generic import GenericPluginBase\n"
                "class Slow(GenericPluginBase):\n"
                "    version = '1.0.0'\n"
                "    def on_load(self):\n"
                "        self.api.release.wait()\n"
                "        self.api.finished.set()\n",
                encoding="utf-8",
            )
            api = API()
            host = GenericPluginHost(api_factory=lambda _: api, hook_timeout=0.05)
            try:
                await host.load_all([folder])
            except TimeoutError:
                pass
            else:
                raise AssertionError("Expected a hook timeout")
            assert host.pending_cleanup == ("slow",)
            assert not api.finished.is_set()
            api.release.set()
            async with asyncio.timeout(2):
                while not api.finished.is_set():
                    await asyncio.sleep(0.01)
                while any(not task.done() for task in host._hook_tasks.values()):
                    await asyncio.sleep(0.01)
            await host.unload_all()
            assert not host.plugins
            host.close()

        asyncio.run(main())
        """,
    )
