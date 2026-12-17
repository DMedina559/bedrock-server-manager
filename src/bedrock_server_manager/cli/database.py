import json
import logging
import shutil
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path

import click
import questionary
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from ..context import AppContext
from ..db import models
from ..db.backup import backup_database, get_current_db_revision, restore_database
from ..db.database import run_migrations_downgrade, run_migrations_upgrade
from ..logging import log_operation_error
from ..utils.general import run_async
from .utils import assert_bsm_offline_cli

logger = logging.getLogger(__name__)


def _ensure_db(app_context: AppContext):
    """Initialize the database engine without running auto-migrations."""
    app_context.db.initialize()
    return app_context.db


def _resolve_backup_dir(app_context: AppContext) -> str:
    """Resolve the backups directory without requiring AppContext.load()."""
    if app_context._state is not None:
        configured = app_context.settings.get("paths.backups")
        if configured:
            return str(configured)
    return str(Path(app_context.data_dir) / "backups")


@click.group()
def database():
    """Database management commands."""
    pass


@database.command(name="status")
@click.pass_context
def db_status(ctx: click.Context):
    """Displays current database version and migration status."""
    app_context: AppContext = ctx.obj["app_context"]
    db = _ensure_db(app_context)
    current_rev = run_async(get_current_db_revision(db.engine))
    head_rev = db._get_head_revision()

    click.echo(f"Current Database Revision: {current_rev or 'Unstamped / None'}")
    click.echo(f"Latest Available Head Revision: {head_rev or 'Unknown'}")
    if current_rev == head_rev and head_rev is not None:
        click.secho("Database is up to date!", fg="green")
    else:
        click.secho(
            "Database pending upgrade. Run 'bedrock-server-manager database upgrade' to update.",
            fg="yellow",
        )


@database.command()
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Skip confirmation prompts and automatically backup.",
)
@click.pass_context
def upgrade(ctx: click.Context, yes: bool):  # noqa: C901
    """Upgrades the database to the latest version, stamping it if necessary."""
    app_context: AppContext = ctx.obj["app_context"]
    assert_bsm_offline_cli(app_context, operation_name="Database upgrade")
    db = _ensure_db(app_context)
    alembic_ini_path = files("bedrock_server_manager").joinpath("db/alembic.ini")
    alembic_cfg = Config(str(alembic_ini_path))
    alembic_cfg.set_main_option("skip_logging_config", "true")

    # --- Backup Database ---
    sync_db_url = db._get_sync_db_url()
    alembic_cfg.set_main_option("sqlalchemy.url", sync_db_url)

    click.echo("Creating database backup before upgrading...")
    try:
        backup_dir = _resolve_backup_dir(app_context)
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        output = f"{backup_dir}/db_data_backup_{timestamp}.json"
        run_async(backup_database(db, output))
        click.secho(f"Database data backup successful! Saved to {output}", fg="green")
    except Exception as e:

        click.secho(f"Failed to create database backup: {e}", fg="red")
        if not yes and not click.confirm(
            "Do you want to continue without a backup?", default=False
        ):
            raise click.Abort()

    # --- Run Migrations ---
    try:
        sync_engine = create_engine(sync_db_url, hide_parameters=True)

        with sync_engine.begin() as connection:
            alembic_cfg.attributes["connection"] = connection

            # Check if the database is at the latest revision. If not, stamp it.
            # This handles both missing alembic_version table and empty table cases.
            inspector = inspect(connection)
            is_managed = inspector.has_table("alembic_version")
            current_rev = None
            if is_managed:
                from sqlalchemy import text

                current_rev = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one_or_none()

            if not is_managed or not current_rev:
                message = (
                    "Unmanaged database detected."
                    if not is_managed
                    else "Database is missing revision hash."
                )

                # Detect if the database has old columns or not.
                has_config_column = False
                if inspector.has_table("plugins"):
                    columns = [c["name"] for c in inspector.get_columns("plugins")]
                    if "config" in columns:
                        has_config_column = True
                if inspector.has_table("servers") and not has_config_column:
                    columns = [c["name"] for c in inspector.get_columns("servers")]
                    if "config" in columns:
                        has_config_column = True

                if has_config_column:
                    click.secho(
                        f"{message} Stamping with the baseline migration version...",
                        fg="yellow",
                    )
                    # Stamp with the initial schema baseline so subsequent migrations can run
                    if is_managed:
                        from sqlalchemy import text

                        connection.execute(text("DELETE FROM alembic_version"))
                        connection.execute(
                            text(
                                "INSERT INTO alembic_version (version_num) VALUES ('f2a7eb2d7c36')"
                            )
                        )
                    else:
                        command.stamp(alembic_cfg, "f2a7eb2d7c36")
                    click.secho("Database stamped with baseline.", fg="green")
                elif inspector.has_table("server_bans") or inspector.has_table("users"):
                    click.secho(
                        f"{message} Database appears to be fully upgraded but unstamped. Stamping with latest version...",
                        fg="yellow",
                    )
                    # Stamp with the latest migration since create_all() already created it
                    if is_managed:
                        from alembic.script import ScriptDirectory

                        script = ScriptDirectory.from_config(alembic_cfg)
                        head_rev = script.get_current_head()
                        if head_rev:
                            from sqlalchemy import text

                            connection.execute(text("DELETE FROM alembic_version"))
                            connection.execute(
                                text(
                                    "INSERT INTO alembic_version (version_num) VALUES (:rev)"
                                ),
                                {"rev": head_rev},
                            )
                    else:
                        command.stamp(alembic_cfg, "head")
                    click.secho("Database stamped with latest.", fg="green")
                else:
                    # Brand new empty DB that somehow reached here without _ensure_tables_created catching it
                    click.secho(
                        "Empty database detected. Running migrations from scratch...",
                        fg="yellow",
                    )

        sync_engine.dispose()

        # Upgrade Database after releasing the sync write transaction/lock
        click.echo("Running database upgrade...")
        run_async(run_migrations_upgrade(app_context.db))
        click.echo("Database upgrade complete.")

        # --- Check for Admin User ---
        async def _check_admin():
            async with app_context.db.session_manager() as db:
                result = await db.execute(
                    select(models.User).filter(models.User.role == "admin")
                )
                return result.scalars().first()

        admin_user = run_async(_check_admin())
        if not admin_user:
            click.secho("\nWarning: No admin user found in the database.", fg="yellow")
            click.echo("Please run the web server to create an initial admin user.")

    except Exception as e:
        error_msg = str(e)
        if not error_msg:
            error_msg = repr(e)
        click.secho(
            f"An error occurred during the database upgrade: {error_msg}", fg="red"
        )
        raise click.Abort()


@database.command()
@click.option(
    "--revision",
    "-r",
    default="-1",
    help="The revision to downgrade to (e.g., -1 for previous, or a specific revision ID).",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Skip confirmation prompts.",
)
@click.pass_context
def downgrade(ctx: click.Context, revision: str, yes: bool = False):
    """Downgrades the database to a previous version."""
    app_context: AppContext = ctx.obj["app_context"]
    assert_bsm_offline_cli(app_context, operation_name="Database downgrade")
    db = _ensure_db(app_context)
    alembic_ini_path = files("bedrock_server_manager").joinpath("db/alembic.ini")
    alembic_cfg = Config(str(alembic_ini_path))
    alembic_cfg.set_main_option("skip_logging_config", "true")

    sync_db_url = db._get_sync_db_url()
    alembic_cfg.set_main_option("sqlalchemy.url", sync_db_url)

    click.secho(
        "WARNING: Downgrading the database can lead to data loss.",
        fg="yellow",
        bold=True,
    )
    if not yes and not click.confirm(
        "Are you sure you want to proceed?", default=False
    ):
        raise click.Abort()

    # --- Backup Database ---
    if sync_db_url.startswith("sqlite:"):
        from sqlalchemy.engine.url import make_url

        db_path = make_url(sync_db_url).database
        backup_dir = _resolve_backup_dir(app_context)
        if db_path and db_path != ":memory:" and backup_dir:
            Path(backup_dir).mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = str(
                Path(backup_dir) / f"db_backup_pre_downgrade_{timestamp}.sqlite3"
            )
            try:
                shutil.copy(db_path, backup_path)
                click.secho(f"Database backed up to {backup_path}", fg="green")
            except Exception as e:
                click.secho(f"Failed to create database backup: {e}", fg="red")
                if not yes and not click.confirm(
                    "Do you want to continue without a backup?", default=False
                ):
                    raise click.Abort()

    try:
        click.echo(f"Running database downgrade to revision: {revision}...")
        run_async(run_migrations_downgrade(app_context.db, revision))
        click.echo("Database downgrade complete.")

    except Exception as e:
        click.secho(f"An error occurred during the database downgrade: {e}", fg="red")
        raise click.Abort()


@database.command(name="backup")
@click.option(
    "--output",
    "-o",
    type=click.Path(),
    help="The output path for the JSON backup file. If not provided, it will be saved in the configured backups directory.",
)
@click.pass_context
def backup_db(ctx: click.Context, output: str | None):
    """Backups all database records to a JSON file."""
    app_context: AppContext = ctx.obj["app_context"]
    source_db = _ensure_db(app_context)

    if not output:
        backup_dir = _resolve_backup_dir(app_context)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        output = f"{backup_dir}/db_data_backup_{timestamp}.json"

    click.echo("Backing up database to JSON...")
    try:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        run_async(backup_database(source_db, output))
        click.secho(f"Database data backup successful! Saved to {output}", fg="green")
    except Exception as e:
        log_operation_error(
            logger, "Database backup failed for '%s': %s", output, e, error=e
        )
        click.secho(
            "Database backup failed; see the application log for details.",
            fg="red",
            err=True,
        )
        raise click.Abort()


@database.command(name="restore")
@click.option(
    "--input",
    "-i",
    type=click.Path(exists=True, dir_okay=False),
    required=True,
    help="The input path for the JSON backup file.",
)
@click.pass_context
def restore_db(ctx: click.Context, input: str):
    """Restores database records from a JSON file. Wipes existing data!"""
    app_context: AppContext = ctx.obj["app_context"]
    assert_bsm_offline_cli(app_context, operation_name="Database restore")
    target_db = _ensure_db(app_context)

    click.secho("Database Restore Utility", fg="cyan", bold=True)
    click.echo(f"This utility will restore data from: {input}")
    click.secho(
        "WARNING: This operation will WIPE ALL EXISTING DATA in the current database before restoring.",
        fg="red",
        bold=True,
    )

    if not questionary.confirm(
        "Are you absolutely sure you want to proceed? ALL CURRENT DATA WILL BE LOST.",
        default=False,
    ).ask():
        click.secho("Operation cancelled.", fg="yellow")
        raise click.Abort()

    try:
        with open(input, "r") as f:
            backup_data = json.load(f)
    except Exception as e:
        click.secho(f"Failed to read backup file: {e}", fg="red")
        raise click.Abort()

    # Check for version mismatch
    current_db_rev = run_async(get_current_db_revision(target_db.engine))
    backup_rev = backup_data.get("_metadata", {}).get("alembic_version")

    if current_db_rev and backup_rev and current_db_rev != backup_rev:
        click.secho("\nWARNING: Database version mismatch!", fg="yellow", bold=True)
        click.secho(f"Current database version: {current_db_rev}", fg="yellow")
        click.secho(f"Backup file database version: {backup_rev}", fg="yellow")
        click.secho(
            "Restoring data to a different schema version may cause errors or data corruption.",
            fg="red",
        )
        if not questionary.confirm(
            "Do you still want to proceed despite the version mismatch?", default=False
        ).ask():
            click.secho("Operation cancelled.", fg="yellow")
            raise click.Abort()
    elif not backup_rev:
        click.secho(
            "\nWARNING: The backup file does not contain database version metadata.",
            fg="yellow",
        )
        if not questionary.confirm(
            "Do you want to proceed without version verification?", default=True
        ).ask():
            click.secho("Operation cancelled.", fg="yellow")
            raise click.Abort()

    click.echo("Wiping existing data and restoring...")
    try:
        run_async(restore_database(target_db, backup_data))
        click.secho("\nDatabase data restore successful!", fg="green")
    except Exception as e:
        click.secho(f"\nAn error occurred during data restore: {e}", fg="red")
        click.secho(
            "The database might be in an inconsistent state. Please restore from a secure backup.",
            fg="yellow",
        )
        raise click.Abort()
