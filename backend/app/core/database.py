from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()

if settings.app_database_url.startswith("sqlite:///"):
    database_path = settings.app_database_url.removeprefix("sqlite:///")
    if database_path != ":memory:":
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)

is_sqlite = settings.app_database_url.startswith("sqlite")
connect_args = (
    {
        "check_same_thread": False,
        # Wait for a competing SQLite writer instead of failing after the
        # default 5 seconds. The workflow heartbeat writes concurrently with
        # node-result writes, so a short lock must not kill the lease.
        "timeout": 30,
    }
    if is_sqlite
    else {}
)
engine = create_engine(settings.app_database_url, connect_args=connect_args)

if is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            # WAL lets readers proceed while a node result is being written;
            # the busy timeout makes a second writer wait instead of raising
            # "database is locked" immediately.
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def create_db_and_tables() -> None:
    if settings.app_env != 'test':
        raise RuntimeError('create_all is test-only; run alembic upgrade head')
    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
