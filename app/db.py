import os
import re
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session


def redact(message: str) -> str:
    """Remove anything that looks like a database credential before logging."""
    message = re.sub(r"postgres(?:ql)?(?:\+\w+)?://[^\s'\"]+", "<db-url>", message)
    return re.sub(r"password=\S+", "password=***", message)


@lru_cache
def get_engine() -> Engine:
    """Create the engine on first use, so a bad config gives a 503, not a crash.

    A failed call is not cached, so the next call tries again.
    """
    value = os.environ.get("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not set")
    # Neon gives postgresql://...; SQLAlchemy needs the driver named for psycopg 3.
    url = make_url(value).set(drivername="postgresql+psycopg")
    return create_engine(
        url,
        hide_parameters=True,  # keep submitted values out of error messages
        pool_pre_ping=True,  # test a pooled connection before using it
        pool_recycle=300,  # replace connections older than 5 minutes
        pool_timeout=10,  # max seconds to wait for a free pooled connection
        connect_args={"connect_timeout": 10},  # max seconds to open a connection
    )


def get_session() -> Iterator[Session]:
    """One database session per request. Uncommitted work is rolled back."""
    with Session(get_engine()) as session:
        yield session
