"""Unit tests for the Windows SCM service wrapper."""

import threading
from types import SimpleNamespace

from bedrock_server_manager.services.lifecycle import LifecyclePhase
from bedrock_server_manager.web.hosting import windows_service as ws_mod


def _make_service(monkeypatch, *, run_fn):
    statuses: list[int] = []
    fake_win32service = SimpleNamespace(
        SERVICE_START_PENDING=2,
        SERVICE_STOP_PENDING=3,
        SERVICE_RUNNING=4,
        SERVICE_STOPPED=1,
    )
    monkeypatch.setattr(ws_mod, "win32service", fake_win32service)
    monkeypatch.setattr(ws_mod, "PYWIN32_AVAILABLE", False)
    monkeypatch.setattr(ws_mod, "servicemanager", None)
    monkeypatch.setattr(
        "bedrock_server_manager.web.main.run_web_server",
        run_fn,
    )
    monkeypatch.setattr(ws_mod.os, "chdir", lambda _path: None)

    svc = ws_mod.WebServerWindowsService.__new__(ws_mod.WebServerWindowsService)
    svc._svc_name_ = "BSMTestService"
    svc.app_context = None
    svc.shutdown_event = threading.Event()
    from bedrock_server_manager.web.hosting.runtime import WebRuntime

    svc.runtime = WebRuntime()
    svc.logger = ws_mod.logger
    reported_running = threading.Event()

    def report_status(status, **kwargs):
        statuses.append(status)
        if status == fake_win32service.SERVICE_RUNNING:
            reported_running.set()

    svc.ReportServiceStatus = report_status
    return svc, statuses, fake_win32service, reported_running


def test_windows_service_lifecycle_ready_and_stop(monkeypatch):
    def fake_run_web_server(_ctx, runtime):
        runtime.ready()
        while not runtime.snapshot().shutdown_requested:
            threading.Event().wait(0.02)

    svc, statuses, win32, reported_running = _make_service(
        monkeypatch, run_fn=fake_run_web_server
    )

    def stop_once_ready():
        assert reported_running.wait(5)
        svc.SvcStop()

    stopper = threading.Thread(target=stop_once_ready, daemon=True)
    stopper.start()
    svc.SvcDoRun()
    stopper.join(timeout=5)

    assert win32.SERVICE_START_PENDING in statuses
    assert win32.SERVICE_RUNNING in statuses
    assert win32.SERVICE_STOP_PENDING in statuses
    assert statuses[-1] == win32.SERVICE_STOPPED
    assert svc.runtime.snapshot().phase in {
        LifecyclePhase.READY,
        LifecyclePhase.STOPPING,
        LifecyclePhase.STOPPED,
    }


def test_windows_service_reports_stopped_on_web_crash(monkeypatch):
    def crashing_run(_ctx, runtime):
        raise RuntimeError("bind failed")

    svc, statuses, win32, _ = _make_service(monkeypatch, run_fn=crashing_run)
    svc.SvcDoRun()

    assert statuses[0] == win32.SERVICE_START_PENDING
    assert win32.SERVICE_RUNNING not in statuses
    assert statuses[-1] == win32.SERVICE_STOPPED


def test_windows_service_stays_running_across_restart_and_stops_generation_two(
    monkeypatch,
):
    from bedrock_server_manager.web.hosting.runtime import WebHostController, WebRuntime

    gen2_ready = threading.Event()
    gen_ids: list[str] = []

    def fake_run_web_server(_ctx, *, hosting_mode, runtime, host_controller):
        assert hosting_mode == "windows_service"
        gen_ids.append(runtime.instance_id)
        runtime.attach(lambda: None)
        runtime.ready()
        # Simulate an in-process HTTP restart into Generation 2.
        runtime.request_restart("administrator")
        runtime.finish()

        runtime2 = WebRuntime(hosting_mode="windows_service", restart_supported=True)
        host_controller.bind_runtime(runtime2)
        gen_ids.append(runtime2.instance_id)
        runtime2.attach(lambda: None)
        runtime2.ready()
        gen2_ready.set()
        while not runtime2.snapshot().shutdown_requested:
            threading.Event().wait(0.02)
        runtime2.finish()

    svc, statuses, win32, reported_running = _make_service(
        monkeypatch, run_fn=fake_run_web_server
    )
    svc.host = WebHostController(
        hosting_mode="windows_service",
        restart_supported=True,
        on_runtime_change=svc._on_runtime_change,
    )
    svc.runtime = WebRuntime(
        hosting_mode="windows_service", restart_supported=True, host=svc.host
    )
    svc.host.bind_runtime(svc.runtime)

    def stop_after_gen2():
        assert reported_running.wait(5)
        assert gen2_ready.wait(5)
        svc.SvcStop()

    stopper = threading.Thread(target=stop_after_gen2, daemon=True)
    stopper.start()
    svc.SvcDoRun()
    stopper.join(timeout=5)

    assert len(gen_ids) == 2
    assert gen_ids[0] != gen_ids[1]
    assert svc.runtime.instance_id == gen_ids[1]
    assert svc.runtime.snapshot().shutdown_reason == "service"
    assert win32.SERVICE_RUNNING in statuses
    assert statuses[-1] == win32.SERVICE_STOPPED
