import os
from collections.abc import Generator

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL environment variable is not set. "
        "Please configure it in your .env file."
    )

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def ensure_schema_updates() -> None:
    """Apply additive column migrations for Day 3-5 fields on existing tables."""
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "postgresql":
        alter_statements = [
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS customer_id INTEGER REFERENCES customers(id)",
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS approved_by VARCHAR(100)",
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ",
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS processed_at TIMESTAMPTZ",
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128)",
            "ALTER TABLE refunds ADD COLUMN IF NOT EXISTS error_reason VARCHAR(255)",
            "ALTER TABLE refunds ALTER COLUMN status TYPE VARCHAR(30)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_refunds_idempotency_key ON refunds (idempotency_key)",
        ]
        with engine.begin() as conn:
            for stmt in alter_statements:
                conn.execute(text(stmt))


def get_db() -> Generator[Session, None, None]:
    """Provide a transactional database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
