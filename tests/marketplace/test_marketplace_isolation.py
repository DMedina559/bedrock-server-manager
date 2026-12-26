"""Standalone isolation tests for MarketplaceService with injected protocols."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from bedrock_server_manager.error import InternetConnectivityError, UserInputError
from bedrock_server_manager.marketplace.service import MarketplaceService


@dataclass
class _FakeSettings:
    config_dir: str


class _FakeHost:
    def __init__(self, config_dir: str) -> None:
        self._settings = _FakeSettings(config_dir=config_dir)

    @property
    def storage(self) -> Any:
        return None

    @property
    def settings(self) -> Any:
        return self._settings

    @property
    def plugin_manager(self) -> Any:
        return None

    @property
    def plugin_service(self) -> Any:
        return None


async def test_marketplace_service_accepts_injected_host_version_and_connectivity(
    tmp_path,
) -> None:
    checks: list[bool] = []

    async def _offline() -> bool:
        checks.append(False)
        return False

    service = MarketplaceService(
        _FakeHost(str(tmp_path)),
        app_version="9.9.9-test",
        connectivity_check=_offline,
    )
    assert service.app_version == "9.9.9-test"
    with pytest.raises(UserInputError):
        service.get_provider("unknown")
    with pytest.raises(InternetConnectivityError):
        await service._check_connectivity()
    assert checks == [False]
