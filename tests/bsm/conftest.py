"""Shared BSM integration fixtures; application I/O stays on the pytest event loop."""

from bsm_test_utils.fixtures import (  # noqa: F401
    bedrock_download_archives,
    bedrock_download_catalog,
    dummy_server_template,
    dummy_server_zip,
    mock_bedrock_api,
    mock_http_server,
    valid_behavior_pack_zip,
    valid_mcworld_zip,
)

from tests.fixtures.application import *  # noqa: F401, F403
from tests.fixtures.system_service import *  # noqa: F401, F403
from tests.fixtures.websocket import *  # noqa: F401, F403
