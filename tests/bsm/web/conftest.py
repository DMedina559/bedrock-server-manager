"""Shared web test fixtures, including cached read-only OpenAPI contract."""

import pytest

from bedrock_server_manager.web.contract import export_contract


@pytest.fixture(scope="session")
def core_openapi_schema():
    """Cached core OpenAPI contract for read-only schema/metadata assertions."""
    return export_contract()
