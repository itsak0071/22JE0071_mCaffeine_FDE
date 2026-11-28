import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import get_engine, redact

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("app")

app = FastAPI(title="PO Approval Tool")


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
