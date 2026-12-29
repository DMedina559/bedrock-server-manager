"""
Tests for the error.py module.
"""

import pytest

from bedrock_server_manager.error import (
    AppFileNotFoundError,
    CommandNotFoundError,
    IncompleteOperationError,
)


@pytest.mark.parametrize(
    ("args", "expected_desc", "expected_msg"),
    [
        (
            ("/some/path", "My config"),
            "My config",
            "My config not found at path: /some/path",
        ),
        (
            ("/some/path",),
            "Required file or directory",
            "Required file or directory not found at path: /some/path",
        ),
    ],
)
def test_app_file_not_found_error(args, expected_desc, expected_msg):
    err = AppFileNotFoundError(*args)
    assert err.path == "/some/path"
    assert err.description == expected_desc
    assert str(err) == expected_msg
    assert isinstance(err, FileNotFoundError)


@pytest.mark.parametrize(
    ("args", "expected_msg_attr", "expected_str"),
    [
        (
            ("unzip", "Cannot find command"),
            "Cannot find command",
            "Cannot find command: 'unzip'",
        ),
        (
            ("unzip",),
            "System command not found",
            "System command not found: 'unzip'",
        ),
    ],
)
def test_command_not_found_error(args, expected_msg_attr, expected_str):
    err = CommandNotFoundError(*args)
    assert err.command_name == "unzip"
    assert err.message == expected_msg_attr
    assert str(err) == expected_str


def test_incomplete_operation_error_preserves_result():
    payload = {"completed": 1, "failed": 1}
    err = IncompleteOperationError("Partial failure", result=payload)
    assert str(err) == "Partial failure"
    assert err.result == payload


def test_classify_failure_maps_permission_error_to_403():
    from bedrock_server_manager.failures import classify_failure

    info = classify_failure(PermissionError("denied"))
    assert info.error.code == "forbidden"
    assert info.status_code == 403
    assert info.expected is False
