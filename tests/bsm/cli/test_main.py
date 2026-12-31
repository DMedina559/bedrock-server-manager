"""Root CLI owns resources for the lifetime of its Click context."""

from unittest.mock import AsyncMock, MagicMock

from bedrock_server_manager import __main__ as main


def test_cli_closes_context_before_command_returns(runner, monkeypatch):
    context = MagicMock()
    context._diagnostics = MagicMock()
    context._diagnostics.close = AsyncMock()
    context._db = MagicMock()

    class FakeContext:
        def __new__(cls, **kwargs):
            return context

    monkeypatch.setattr(main, "AppContext", FakeContext)
    cli = main.create_cli_app()

    @cli.command("database-test")
    def cmd():
        pass

    # Avoid loading a real database while exercising the actual Click cleanup.
    cli.commands["database"] = cli.commands.pop("database-test")
    result = runner.invoke(cli, ["database"])
    assert result.exit_code == 0, result.output
    context._diagnostics.close.assert_awaited_once()
    context._db.close.assert_called_once()
