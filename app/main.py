import logging
import os
import re
from functools import lru_cache

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("app")

app = FastAPI(title="PO Approval Tool")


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
        pool_pre_ping=True,  # test a pooled connection before using it
        pool_recycle=300,  # replace connections older than 5 minutes
        pool_timeout=10,  # max seconds to wait for a free pooled connection
        connect_args={"connect_timeout": 10},  # max seconds to open a connection
    )


@app.exception_handler(Exception)
def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "Unhandled error on %s %s: %s: %s",
        request.method,
        request.url.path,
        type(exc).__name__,
        redact(str(exc)),
    )
    return JSONResponse({"detail": "Something went wrong."}, status_code=500)


@app.get("/")
def home():
    return {"message": "PO Approval Tool is running"}


@app.get("/health")
def health():
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error(
            "Health check failed: %s: %s", type(exc).__name__, redact(str(exc))
        )
        return JSONResponse(
            {"status": "error", "database": "unreachable"}, status_code=503
        )
    return {"status": "ok", "database": "reachable"}
