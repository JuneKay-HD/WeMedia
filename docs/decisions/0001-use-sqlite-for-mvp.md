# ADR 0001: Use SQLite for the MVP

- Status: Accepted for MVP
- Scope: Local development and single-instance demonstrations

## Decision

Use SQLite as the default task database and SQLAlchemy as the persistence boundary. Do not require PostgreSQL, Redis, or Celery to run the first skeleton.

## Why it is suitable now

- It requires no separate database service or credentials.
- A database file can be created automatically on first startup.
- Transactions, indexes, JSON serialization, and the current task model are sufficient for the MVP.
- SQLAlchemy keeps most repository code portable to PostgreSQL.
- It shortens setup time and makes automated tests simpler.

## Constraints

- SQLite has one writer at a time and is not suitable for sustained concurrent task updates.
- Multiple API or worker processes must not share the database file over a network filesystem.
- JSON columns do not provide the same indexing and query features as PostgreSQL JSONB.
- The MVP uses `create_all`; schema evolution will require Alembic before real deployments.
- In-process background tasks are lost if the API process exits.

## Migration trigger

Move to PostgreSQL and Celery/Redis when any of these becomes true:

- multiple API or worker instances are required;
- content generation jobs run concurrently at meaningful volume;
- task history needs operational reporting or JSON-field queries;
- durable retries and recovery after process restarts are required;
- the application is deployed for real users rather than a local demo.

Before migration, add Alembic, generate a baseline migration, configure PostgreSQL through `APP_DATABASE_URL`, and run repository integration tests against both databases.

