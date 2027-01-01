"""Standalone tests for foundation.logging formatting, redaction, filters, and pruning."""

import json
import logging
import os
import warnings

import pytest

from bedrock_server_manager import logging as bsm_logging
from bedrock_server_manager.logging import _prune_old_logs


@pytest.fixture(autouse=True)
def isolated_logging():
    root = logging.getLogger()
    handlers, level, disabled = root.handlers[:], root.level, root.disabled
    configured = bsm_logging._logging_configured
    dependency_levels = {
        name: logging.getLogger(name).level
        for name in ("aiosqlite", "sqlalchemy.engine", "httpcore", "httpx", "httpx2")
    }
    warnings_handler = logging._warnings_showwarning
    warning_logger = logging.getLogger("py.warnings")
    warning_handlers = warning_logger.handlers[:]
    root.handlers = []
    root.disabled = False
    bsm_logging._logging_configured = False
    with warnings.catch_warnings():
        try:
            yield root
        finally:
            for handler in root.handlers[:]:
                handler.close()
                root.removeHandler(handler)
            root.handlers = handlers
            root.setLevel(level)
            root.disabled = disabled
            for name, dependency_level in dependency_levels.items():
                logging.getLogger(name).setLevel(dependency_level)
            bsm_logging._logging_configured = configured
            logging._warnings_showwarning = warnings_handler
            warning_logger.handlers = warning_handlers


def test_prune_old_logs(tmp_path):
    for i in range(7):
        path = tmp_path / f"bedrock_server_manager_{i}.log"
        path.write_text(f"log {i}")
        os.utime(path, (1000000000 + i, 1000000000 + i))
    unrelated = tmp_path / "server.log"
    unrelated.write_text("retain unrelated logs")
    _prune_old_logs(str(tmp_path), keep=5)
    # Pruning reserves a slot for the log created immediately afterward.
    assert {path.name for path in tmp_path.glob("bedrock_server_manager_*.log")} == {
        f"bedrock_server_manager_{i}.log" for i in range(3, 7)
    }
    assert unrelated.read_text() == "retain unrelated logs"


def test_formatter_redacts_credentials_and_controls_without_changing_record():
    formatter = bsm_logging.ApplicationFormatter("%(message)s")
    for message, secret in (
        ("URL https://user:my-password@example.com/path", "my-password"),
        ("GET /register?token=private-token&role=admin", "private-token"),
        ('{"password": "two secret words"}', "two secret words"),
        ("Authorization: Bearer private-bearer", "private-bearer"),
        ("access_token='private-token'", "private-token"),
        ("GET /app/register/private-link-token", "private-link-token"),
        ("GET /api/register/validate/private-invite", "private-invite"),
        ("POST /api/register/private-post-invite", "private-post-invite"),
        (
            "POST /ingress/test/api/register/private-prefixed-invite",
            "private-prefixed-invite",
        ),
    ):
        record = logging.LogRecord(
            "example", logging.WARNING, __file__, 1, "%s", (message,), None
        )
        rendered = formatter.format(record)
        assert secret not in rendered
        assert "[redacted]" in rendered
        assert record.getMessage() == message

    control_record = logging.LogRecord(
        "plugin\nINFO: forged\u2028",
        logging.INFO,
        __file__,
        1,
        '{"password":"first\\"second secret", "jwt_secret_key":"jwt-secret"}',
        (),
        None,
    )
    output = bsm_logging.ApplicationFormatter("%(name)s: %(message)s").format(
        control_record
    )
    assert "second secret" not in output
    assert "jwt-secret" not in output
    assert "\n" not in output
    assert "\u2028" not in output
    assert "\\x0a" in output

    utc_record = logging.LogRecord(
        "example", logging.INFO, __file__, 1, "example", (), None
    )
    utc_record.created = 0
    assert (
        bsm_logging.ApplicationFormatter("%(asctime)s %(message)s").format(utc_record)
        == "1970-01-01T00:00:00.000+00:00 example"
    )

    factor_record = logging.LogRecord(
        "security",
        logging.INFO,
        __file__,
        1,
        'otp=123456 recovery_codes=["private-code-one", "private-code-two"] provisioning_uri="otpauth://private"',
        (),
        None,
    )
    factor_rendered = formatter.format(factor_record)
    assert "123456" not in factor_rendered
    assert "private-code" not in factor_rendered
    assert "otpauth://private" not in factor_rendered

    for kind in ("it", "td"):
        secret = f"bsm_{kind}_" + "a" * 32 + "." + "s" * 43
        for text_msg in (
            secret,
            json.dumps({"trusted_device_token": secret}),
            "Cookie: bsm_trusted_device_" + "a" * 32 + "=" + secret,
            "X-BSM-Trusted-Device-Token: " + secret,
            "Verification failed: " + secret,
        ):
            rec = logging.LogRecord(
                "security", logging.ERROR, __file__, 1, "%s", (text_msg,), None
            )
            out = formatter.format(rec)
            assert secret not in out and "[redacted]" in out


def test_retry_failure_reporting_and_recovery(caplog, monkeypatch):
    from bedrock_server_manager.foundation import logging as foundation_logging

    logger = logging.getLogger("retry-test")
    reporter = bsm_logging.RepeatedFailureReporter(logger)
    now = [0.0]
    monkeypatch.setattr(foundation_logging.time, "monotonic", lambda: now[0])
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            reporter.report(
                "app log", "Could not read %s: %s; retrying.", OSError("access denied")
            )
        assert len(caplog.records) == 1
        now[0] = 60.0
        reporter.report(
            "app log", "Could not read %s: %s; retrying.", OSError("access denied")
        )
        reporter.recover("app log")
        reporter.recover("app log")
        assert len(caplog.records) == 3
        assert caplog.records[-1].levelno == logging.INFO
        assert "recovered" in caplog.records[-1].message


def test_propagated_and_wrapped_failure_is_reported_once(caplog):
    logger = logging.getLogger("operation-test")
    with caplog.at_level(logging.DEBUG):
        try:
            raise RuntimeError("filesystem unavailable")
        except RuntimeError as original:
            bsm_logging.log_operation_error(
                logger, "Backup failed: %s", original, error=original
            )
            wrapped = RuntimeError("API operation failed")
            wrapped.__cause__ = original
            bsm_logging.log_operation_error(
                logger, "HTTP operation failed", error=wrapped
            )
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.ERROR
    assert caplog.records[0].exc_info is not None


def test_expected_operation_rejection_is_debug_only(caplog):
    from bedrock_server_manager.error import UserInputError

    error = UserInputError("Invalid backup selection")
    with caplog.at_level(logging.DEBUG):
        bsm_logging.log_operation_error(
            logging.getLogger("operation-test"),
            "Request rejected: %s",
            error,
            error=error,
        )
    assert caplog.records[-1].levelno == logging.DEBUG
    assert caplog.records[-1].exc_info is None


def test_fallback_failure_is_reported_separately(caplog):
    logger = logging.getLogger("operation-test")
    with caplog.at_level(logging.ERROR):
        try:
            raise RuntimeError("first failure")
        except RuntimeError as first:
            bsm_logging.log_operation_error(
                logger, "First operation failed", error=first
            )
            try:
                raise RuntimeError("fallback failure")
            except RuntimeError as fallback:
                bsm_logging.log_operation_error(
                    logger, "Fallback failed", error=fallback
                )
    assert len(caplog.records) == 2


@pytest.mark.parametrize("verbosity", [logging.INFO, logging.DEBUG])
def test_expected_failure_does_not_hide_operational_failure(caplog, verbosity):
    from bedrock_server_manager.error import UserInputError

    logger = logging.getLogger("operation-escalation")
    expected = UserInputError("selection invalid")
    failure = RuntimeError("automatic backup failed")
    failure.__cause__ = expected
    with caplog.at_level(verbosity):
        bsm_logging.log_operation_error(logger, "Selection rejected", error=expected)
        bsm_logging.log_operation_error(
            logger, "Automatic backup failed", error=failure
        )
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info[1] is failure


def test_missing_essential_file_is_an_operational_error(caplog):
    from bedrock_server_manager.error import AppFileNotFoundError

    with caplog.at_level(logging.INFO):
        bsm_logging.log_operation_error(
            logging.getLogger("operation-test"),
            "Backup file unavailable",
            error=AppFileNotFoundError("world missing"),
        )
    assert caplog.records[-1].levelno == logging.ERROR


def test_transport_filter_suppresses_routine_access_unless_debug_enabled():
    quiet = bsm_logging._TransportFilter(debug_transport=False)
    verbose = bsm_logging._TransportFilter(debug_transport=True)

    access_info = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '127.0.0.1 - "GET /api/info"',
        (),
        None,
    )
    access_warn = logging.LogRecord(
        "uvicorn.access", logging.WARNING, __file__, 1, "access warning", (), None
    )
    ws_open = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "connection open", (), None
    )
    frame_dump = logging.LogRecord(
        "uvicorn.error", logging.DEBUG, __file__, 1, "< TEXT secret-frame", (), None
    )

    assert quiet.filter(access_info) is False
    assert quiet.filter(ws_open) is False
    assert quiet.filter(access_warn) is True
    assert quiet.filter(frame_dump) is False

    assert verbose.filter(access_info) is True
    assert access_info.levelno == logging.DEBUG
    assert verbose.filter(frame_dump) is False


def test_credential_redaction_covers_recovery_key_without_mangling_auth_token_url():
    assert (
        bsm_logging._safe_text("recovery_key=super-secret-value")
        == "recovery_key=[redacted]"
    )
    assert (
        bsm_logging._safe_text(
            "POST /api/v1/auth/token: 401: Incorrect username or password"
        )
        == "POST /api/v1/auth/token: 401: Incorrect username or password"
    )
    assert bsm_logging._safe_text("token=abc123") == "token=[redacted]"


def test_invalid_log_int_overrides_fall_back_safely():
    assert bsm_logging._coerce_int_override("not-an-int", 5, minimum=1) == 5
    assert bsm_logging._coerce_int_override(True, 5, minimum=1) == 5
    assert bsm_logging._coerce_int_override(-5, 5, minimum=0) == 5
    assert bsm_logging._coerce_int_override(12, 5, minimum=1) == 12
