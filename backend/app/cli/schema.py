"""Read-only readiness command: python -m app.cli.schema."""
from app.core.database import engine
from app.core.schema import assert_schema_ready

if __name__ == '__main__':
    assert_schema_ready(engine)
    print('Schema is at Alembic head')
