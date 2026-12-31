"""Shared BSM integration fixtures; application I/O stays on the pytest event loop."""

from bsm_test_utils.fixtures import *  # noqa: F401, F403

from tests.fixtures.application import *  # noqa: F401, F403
from tests.fixtures.system_service import *  # noqa: F401, F403
from tests.fixtures.websocket import *  # noqa: F401, F403
