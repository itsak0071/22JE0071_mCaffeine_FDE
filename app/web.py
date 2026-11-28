"""Shared page rendering and display formats."""

from datetime import timedelta, timezone
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.security import new_token

IST = timezone(timedelta(hours=5, minutes=30))
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def show_money(paise: int | None) -> str:
    """Indian grouping: 25420000 paise -> ₹2,54,200.00"""
    if paise is None:
        return "-"
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(groups + [tail]) + f".{rest:02d}"


templates.env.filters["money"] = show_money
templates.env.filters["day"] = lambda value: value.strftime("%d-%m-%Y") if value else "-"
templates.env.filters["moment"] = lambda value: value.astimezone(IST).strftime(
    "%d-%m-%Y %H:%M:%S IST"
)


def csrf_token(request: Request) -> str:
    if "csrf_token" not in request.session:
        request.session["csrf_token"] = new_token()
    return request.session["csrf_token"]


def page(request: Request, name: str, status_code: int = 200, **context):
    context["csrf_token"] = csrf_token(request)
    response = templates.TemplateResponse(
        request, name, context, status_code=status_code
    )
    response.headers["Cache-Control"] = "no-store"
    return response
