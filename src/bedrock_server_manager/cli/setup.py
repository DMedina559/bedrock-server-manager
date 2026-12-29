import logging

import click
import questionary
from sqlalchemy.engine.url import make_url

from ..config import bcm_config
from ..config.const import app_name_title
from ..context import AppContext
from ..logging import log_operation_error
from ..utils.general import run_async
from .service import interactive_web_service_workflow
from .utils import assert_bsm_offline_cli

logger = logging.getLogger(__name__)


def _ask_or_abort(answer):
    if answer is None:
        raise click.Abort()
    return answer


def _is_valid_port(text: str) -> bool:
    return text.isdigit() and 1 <= int(text) <= 65535


@click.command("setup", help="Run an interactive setup to configure the manager.")
@click.pass_context
def setup(ctx: click.Context):  # noqa: C901
    """
    An interactive command to guide the user through setting up the
    Bedrock Server Manager. It configures the data directory, web UI settings,
    and database connection.
    """
    app_context: AppContext = ctx.obj["app_context"]
    assert_bsm_offline_cli(app_context, operation_name="Setup configuration")

    try:
        click.secho(f"{app_name_title} - Setup", fg="cyan")

        current_config = bcm_config.load_config()

        # --- Prompt for Data Directory ---
        default_data_dir = bcm_config.get_config_dir()
        data_dir = _ask_or_abort(
            questionary.text(
                "Enter the path for the data directory:",
                default=current_config.get("data_dir", default_data_dir),
            ).ask()
        )
        if data_dir:
            bcm_config.set_config_value("data_dir", data_dir)
            click.secho(f"Data directory set to: {data_dir}", fg="green")

        # --- Prompt for Database URL ---
        click.echo("\n--- Database Configuration ---")
        use_advanced_db = _ask_or_abort(
            questionary.confirm(
                "Do you want to configure an advanced database connection (e.g., PostgreSQL)?",
                default=False,
            ).ask()
        )
        if use_advanced_db:
            db_url = _ask_or_abort(
                questionary.text(
                    "Enter the full database URL (e.g., postgresql://user:pass@host/dbname):",
                    default=current_config.get("db_url", ""),
                ).ask()
            )
            if db_url:

                try:
                    safe_url = make_url(db_url).render_as_string(hide_password=True)
                except Exception:
                    raise click.ClickException(
                        "Invalid database URL format. Check the scheme, host, and credentials syntax."
                    ) from None
                bcm_config.set_config_value("db_url", db_url)
                click.secho(f"Database URL set to: {safe_url}", fg="green")
        else:
            # If they say no, ensure the db_url is cleared so the default is used
            raw_config = bcm_config._read_raw_config()
            if "db_url" in raw_config:
                del raw_config["db_url"]
                bcm_config.save_config(raw_config)
            click.echo("Using the default SQLite database.")

        # --- Load defaults, prompt outside the event loop, then save ---
        async def _load_web_defaults() -> tuple[str, str]:
            if app_context._db is not None:
                await app_context._db.shutdown()
            app_context._db = None
            app_context._db_url = None
            app_context._data_dir = None
            app_context._pre_app_config_cache = None
            app_context._settings = None
            await app_context.load()
            settings = app_context.settings
            default_host = str(settings.get("web.host", "127.0.0.1"))
            default_port = str(settings.get("web.port", "11325"))
            if app_context._db is not None:
                await app_context._db.shutdown()
            return default_host, default_port

        default_host, default_port = run_async(_load_web_defaults())

        click.echo("\n--- Web UI Configuration ---")
        web_host = _ask_or_abort(
            questionary.text(
                "Enter the web UI host address:",
                default=default_host,
            ).ask()
        )
        web_port = _ask_or_abort(
            questionary.text(
                "Enter the web UI port:",
                default=default_port,
                validate=_is_valid_port,
            ).ask()
        )

        async def _save_web_settings() -> None:
            await app_context.load()
            settings = app_context.settings
            if web_host:
                await settings.set("web.host", web_host)
            if web_port:
                await settings.set("web.port", int(web_port))
            if app_context._db is not None:
                await app_context._db.shutdown()

        run_async(_save_web_settings())

        click.secho(
            f"Web UI will be hosted at: http://{web_host}:{web_port}", fg="green"
        )

        # --- Prompt for Service Config ---
        click.echo("\n--- Service Configuration ---")
        configure_service = _ask_or_abort(
            questionary.confirm(
                f"Do you want to configure a system service for {app_name_title}?",
                default=False,
            ).ask()
        )
        if configure_service:
            interactive_web_service_workflow(app_context)
        else:
            click.echo(
                "Skipping service configuration. You can set it up later using the 'service' command."
            )

        click.secho(
            "\nSetup complete! Your settings have been saved.", fg="cyan", bold=True
        )
    except click.ClickException:
        raise
    except (click.Abort, KeyboardInterrupt):
        click.secho("\nOperation cancelled.", fg="yellow")
    except Exception as e:
        log_operation_error(logger, "Interactive setup failed: %s", e, error=e)
        raise click.ClickException("Configuration could not be completed.") from e
