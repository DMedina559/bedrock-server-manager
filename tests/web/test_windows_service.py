"""Unit tests for the Windows SCM service wrapper."""

import threading
from types import SimpleNamespace

from bedrock_server_manager.services.lifecycle import LifecyclePhase
from bedrock_server_manager.web import windows_service as ws_mod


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
    from bedrock_server_manager.web.runtime import WebRuntime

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
