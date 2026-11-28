import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.db import get_engine, redact
from app.routes import auth, pos
from app.security import cookie_secure, get_session_secret
from app.web import templates

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("app")
logging.getLogger("httpx").setLevel(logging.WARNING)  # keep storage URLs out of logs

app = FastAPI(title="PO Approval Tool", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=get_session_secret(),
    session_cookie="po_session",  # always HttpOnly
    same_site="lax",
    https_only=cookie_secure(),
    max_age=8 * 60 * 60,
)
app.include_router(auth.router)
app.include_router(pos.router)


def error_response(request: Request, code: int, message: str):
    """A friendly page for browsers, JSON for curl and scripts."""
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"code": code, "message": message, "user": None},
            status_code=code,
        )
    return JSONResponse({"detail": message}, status_code=code)


@app.exception_handler(HTTPException)
def handle_http_error(request: Request, exc: HTTPException):
    if exc.status_code >= 400:
        logger.warning(
            "%s on %s %s", exc.status_code, request.method, request.url.path
        )
    return error_response(request, exc.status_code, str(exc.detail))


@app.exception_handler(Exception)
def handle_unexpected_error(request: Request, exc: Exception):
    logger.error(
        "Unhandled error on %s %s: %s: %s",
        request.method,
        request.url.path,
        type(exc).__name__,
        redact(str(exc)),
    )
    return error_response(request, 500, "Something went wrong. Please try again.")


@app.get("/")
def home():
    return RedirectResponse("/pos", status_code=303)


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
