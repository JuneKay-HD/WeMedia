"""Read-only schema readiness. Upgrades are always an explicit Alembic step."""

from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory


def expected_heads():
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    return set(ScriptDirectory.from_config(config).get_heads())


def assert_schema_ready(engine):
    with engine.connect() as connection:
        current = set(MigrationContext.configure(connection).get_current_heads())
    if current != expected_heads():
        raise RuntimeError(
            "Database schema is not at head; run alembic upgrade head before starting services"
        )
