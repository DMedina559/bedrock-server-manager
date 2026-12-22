import pytest
from pydantic import ValidationError

from bedrock_server_manager.models import (
    DeleteServerDataRequest,
    GetBedrockProcessInfoRequest,
    GetServerRunningStatusRequest,
    InstallNewServerRequest,
    StartServerRequest,
    StopServerRequest,
)


@pytest.mark.parametrize(
    "model",
    [
        DeleteServerDataRequest,
        GetBedrockProcessInfoRequest,
        GetServerRunningStatusRequest,
        InstallNewServerRequest,
        StartServerRequest,
        StopServerRequest,
    ],
    ids=lambda model: model.__name__,
)
def test_server_requests_reject_empty_name(model):
    with pytest.raises(ValidationError):
        model(server_name="")


@pytest.mark.parametrize(
    "name", ["../outside", "invalid name"], ids=["traversal", "spaces"]
)
def test_install_rejects_invalid_server_names(name):
    with pytest.raises(ValidationError):
        InstallNewServerRequest(server_name=name)
