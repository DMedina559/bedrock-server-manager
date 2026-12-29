# bedrock_server_manager/__main__.py
"""
Main entry point for the Bedrock Server Manager command-line interface.
"""

import asyncio
import logging
import sys

import click

from . import __version__
from .cli import (
    backup,
    cleanup,
    database,
    logs,
    reset_password,
    service,
    setup,
    web,
)
from .config import app_name_title
from .context import AppContext
from .logging import log_separator, setup_logging
from .utils.general import startup_checks


def create_cli_app():
    """Create and configure the CLI application."""

    @click.group(
        invoke_without_command=True,
        context_settings=dict(help_option_names=["-h", "--help"]),
    )
    @click.option(
        "--config-dir",
        type=click.Path(file_okay=False, dir_okay=True, resolve_path=True),
        help="Override the configuration directory.",
    )
    @click.option(
        "--data-dir",
        type=click.Path(file_okay=False, dir_okay=True, resolve_path=True),
        help="Override the application data directory.",
    )
    @click.option(
        "--db-url",
        type=str,
        help="Override the database URL connection string.",
    )
    @click.option(
        "--log-level",
        type=click.Choice(
            ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"], case_sensitive=False
        ),
        help="Set the logging level.",
    )
    @click.version_option(
        __version__, "-v", "--version", message=f"{app_name_title} %(version)s"
    )
    @click.pass_context
    def cli(
        ctx: click.Context,
        config_dir: str | None,
        data_dir: str | None,
        db_url: str | None,
        log_level: str | None,
    ):
        """A comprehensive Web Server for managing Minecraft Bedrock Dedicated Servers."""
        from .config import bcm_config

        # --- Configuration Overrides ---
        bcm_config.set_custom_config_dir(config_dir)
        bcm_config.set_custom_data_dir(data_dir)
        bcm_config.set_custom_db_url(db_url)
        bcm_config.set_custom_log_level(log_level)

        if ctx.invoked_subcommand is None:
            click.echo(ctx.get_help())
            ctx.exit(0)

        def ensure_app_context(*, load: bool = True) -> AppContext:
            existing = (ctx.obj or {}).get("app_context")
            if isinstance(existing, AppContext):
                return existing
            try:
                logger = setup_logging(force_reconfigure=True)
                log_separator(logger, app_name=app_name_title, app_version=__version__)
                logger.info(
                    "Starting %s v%s (CLI context)...", app_name_title, __version__
                )
            except Exception as log_setup_e:
                click.secho(
                    f"CRITICAL ERROR: Failed to set up logging: {log_setup_e}",
                    fg="red",
                    bold=True,
                    err=True,
                )
                sys.exit(1)

            try:
                app_context = AppContext(
                    config_dir=config_dir,
                    data_dir=data_dir,
                    db_url=db_url,
                    log_level=log_level,
                )

                @ctx.call_on_close
                def shutdown_cli_app():
                    """Clean up before Click releases command-owned resources."""
                    logger.debug("Running CLI app shutdown hooks...")
                    try:
                        if app_context._diagnostics is not None:
                            asyncio.run(app_context._diagnostics.close())
                    finally:
                        if app_context._db is not None:
                            app_context._db.close()
                    logger.debug("CLI app shutdown hooks complete.")

                if load:
                    asyncio.run(app_context.load())
                    startup_checks(app_context)
            except Exception as setup_e:
                logger.critical(
                    "An unrecoverable error occurred during CLI application startup: %s",
                    setup_e,
                    exc_info=True,
                )
                click.secho(f"CRITICAL STARTUP ERROR: {setup_e}", fg="red", bold=True)
                sys.exit(1)

            if ctx.obj is not None:
                ctx.obj["app_context"] = app_context
            return app_context

        ctx.obj = {
            "cli": cli,
            "config_dir": config_dir,
            "data_dir": data_dir,
            "db_url": db_url,
            "log_level": log_level,
            "ensure_app_context": ensure_app_context,
        }

        # Lightweight/offline command groups defer or skip logging and AppContext init.
        if ctx.invoked_subcommand in {"backup", "web"}:
            return

        ensure_app_context(load=ctx.invoked_subcommand not in {"setup", "database"})

    # --- Command Assembly ---
    def _add_commands_to_cli():
        """Attach all core CLI command groups and standalone commands."""

        cli.add_command(web.web)
        cli.add_command(cleanup.cleanup)
        cli.add_command(logs.logs)
        cli.add_command(setup.setup)
        cli.add_command(reset_password.reset_password_command)
        cli.add_command(reset_password.reset_mfa_command)
        cli.add_command(service.service)
        cli.add_command(database.database)
        cli.add_command(backup.backup)

    # Call the assembly function to build the CLI with core and plugin commands
    _add_commands_to_cli()

    return cli


def main():
    """Main execution function wrapped for final, fatal exception handling."""
    try:
        cli = create_cli_app()
        cli()
    except Exception as e:
        # This is a last-resort catch-all for unexpected errors not handled by Click.
        logger = logging.getLogger(__name__)
        logger.critical("A fatal, unhandled error occurred.", exc_info=True)
        click.secho(
            f"\nFATAL UNHANDLED ERROR: {type(e).__name__}: {e}", fg="red", bold=True
        )
        click.secho("Please check the logs for more details.", fg="yellow")
        sys.exit(1)


if __name__ == "__main__":
    main()
