import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.access import check_csrf, csrf_user
from app.db import get_session
from app.models import User
from app.security import DUMMY_HASH, LoginBusy, new_token, verify_password
from app.web import page

logger = logging.getLogger("app.auth")
router = APIRouter()


async def form_data(request: Request) -> FormData:
    return await request.form()


@router.get("/login")
def login_page(request: Request):
    return page(request, "login.html", user=None, error=None)


@router.post("/login", dependencies=[Depends(check_csrf)])
def login(
    request: Request,
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    username = str(form.get("username", "")).replace("\x00", "").strip()[:100]
    password = str(form.get("password", ""))[:200]
    user = session.scalar(select(User).where(User.username == username))
    user_id = user.id if user else None
    stored_hash = user.password_hash if user else DUMMY_HASH
    session.close()  # free the database connection before the slow password check
    try:
        valid = verify_password(stored_hash, password)
    except LoginBusy:
        raise HTTPException(503, "Login is busy. Try again shortly.") from None
    if user_id is None or not valid:
        logger.warning("Failed login")
        return page(
            request,
            "login.html",
            status_code=401,
            user=None,
            error="Wrong username or password.",
        )
    # Drop the pre-login session and issue a new CSRF token.
    request.session.clear()
    request.session["user_id"] = user_id
    request.session["csrf_token"] = new_token()
    logger.info("User %s logged in", user_id)
    return RedirectResponse("/pos", status_code=303)


@router.post("/logout", dependencies=[Depends(csrf_user)])
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
