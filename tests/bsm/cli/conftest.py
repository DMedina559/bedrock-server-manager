import pytest
from click.testing import CliRunner

from bedrock_server_manager.foundation.concurrency import run_in_thread


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def invoke_cli(runner, app_context):
    async def _invoke(command, args=(), **kwargs):
        obj = kwargs.pop("obj", {"app_context": app_context})
        return await run_in_thread(
            runner.invoke, command, list(args), obj=obj, **kwargs
        )

    return _invoke
