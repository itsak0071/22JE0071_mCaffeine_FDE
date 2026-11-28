"""Purchase order pages. Each route gets the user first, then calls access.py."""

import secrets
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.access import (
    csrf_user,
    current_user,
    get_visible_po,
    is_owner,
    require_creator,
    require_owner,
    visible_pos_query,
)
from app.db import get_session
from app.models import History, PurchaseOrder, User
from app.routes.auth import form_data
from app.services.extract import read_pdf_text
from app.services import storage, workflow
from app.services.checks import (
    find_problems,
    line_total_calculated,
    parse_date,
    parse_money,
    parse_quantity,
    submit_problems,
)
from app.web import page

router = APIRouter()
LINE_FIELDS = ("sku", "description", "quantity", "unit_price", "line_total")
MAX_LINES = 100


def clean(value: object) -> str:
    return str(value or "").replace("\x00", "").strip()[:500]


def read_form(form: FormData) -> tuple[dict, list[dict], list[str], dict, list[dict]]:
    """Turn typed text into database values. Also return the text to redisplay."""
    errors: list[str] = []

    def read(label, text, parser):
        if not text:
            return None
        try:
            return parser(text)
        except ValueError as exc:
            errors.append(f"{label} {exc}.")
            return None

    typed = {
        name: clean(form.get(name))
        for name in ("po_number", "po_date", "vendor_name", "document_total")
    }
    header = {
        "po_number": typed["po_number"].upper() or None,
        "po_date": read("PO date", typed["po_date"], parse_date),
        "vendor_name": typed["vendor_name"] or None,
        "document_total_paise": read("PO total", typed["document_total"], parse_money),
    }

    columns = [form.getlist(name) for name in LINE_FIELDS]
    count = max(len(column) for column in columns)
    if count > MAX_LINES:
        raise HTTPException(400, f"A PO can have at most {MAX_LINES} lines.")
    lines, typed_lines = [], []
    for index in range(count):
        row = {
            name: clean(column[index]) if index < len(column) else ""
            for name, column in zip(LINE_FIELDS, columns)
        }
        if not any(row.values()):
            continue
        typed_lines.append(row)
        label = f"Line {len(typed_lines)}"
        lines.append(
            {
                "sku": row["sku"] or None,
                "description": row["description"] or None,
                "quantity": read(
                    f"{label} quantity", row["quantity"], parse_quantity
                ),
                "unit_price_paise": read(
                    f"{label} price", row["unit_price"], parse_money
                ),
                "line_total_paise": read(
                    f"{label} total", row["line_total"], parse_money
                ),
            }
        )
    return header, lines, errors, typed, typed_lines


def read_version(form: FormData) -> int:
    value = str(form.get("version", ""))
    if not (value.isascii() and value.isdigit() and len(value) < 10):
        raise HTTPException(400, "The version field is missing or invalid.")
    return int(value)


def plain_amount(paise: int | None) -> str:
    return "" if paise is None else f"{paise // 100}.{paise % 100:02d}"


def unreadable_fields(typed: dict, lines: list[dict]) -> list[tuple[tuple, str]]:
    """Which typed values cannot be parsed, so the form can highlight them."""
    checks = [("po_date", "PO date", typed.get("po_date"), parse_date)]
    checks.append(
        ("document_total", "PO total", typed.get("document_total"), parse_money)
    )
    for number, row in enumerate(lines, start=1):
        for name, parser in (
            ("quantity", parse_quantity),
            ("unit_price", parse_money),
            ("line_total", parse_money),
        ):
            label = f"Line {number} {name.replace('_', ' ')}"
            checks.append((f"{number}.{name}", label, row.get(name), parser))
    found = []
    for key, label, text, parser in checks:
        if text:
            try:
                parser(text)
            except ValueError as exc:
                found.append(((key,), f"{label} {exc}."))
    return found


def show_form(
    request, user, action, typed, lines, version=None, error=None, code=200,
    problems=(), notes=(), notice=None, po_id=None,
):
    if code == 400 and not problems:
        problems = unreadable_fields(typed, lines)
    blank = dict.fromkeys(LINE_FIELDS, "")
    rows = lines + [blank] * max(3, 8 - len(lines))
    return page(
        request,
        "form.html",
        status_code=code,
        user=user,
        action=action,
        typed=typed,
        rows=rows,
        version=version,
        error=error,
        problems=[message for _, message in problems],
        bad={key for keys, _ in problems for key in keys},
        notes=notes,
        notice=notice,
        po_id=po_id,
        line_count=len(lines),
    )


@router.get("/pos")
def list_pos(
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    query = visible_pos_query(user).order_by(PurchaseOrder.id.desc())
    return page(request, "list.html", user=user, pos=session.scalars(query).all())


@router.get("/pos/new")
def new_po(request: Request, user: User = Depends(current_user)):
    require_creator(user)
    return show_form(request, user, "/pos", {}, [])


@router.post("/pos")
def create_po(
    request: Request,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    require_creator(user)
    header, lines, errors, typed, typed_lines = read_form(form)
    user_view = SimpleNamespace(username=user.username, is_creator=user.is_creator)
    if not errors:
        try:
            po_id = workflow.create_po(session, user, header, lines)
            return RedirectResponse(f"/pos/{po_id}", status_code=303)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            return show_form(
                request, user_view, "/pos", typed, typed_lines,
                error=exc.detail, code=409,
            )
    return show_form(
        request, user_view, "/pos", typed, typed_lines,
        error=" ".join(errors), code=400,
    )


def limit_upload(request: Request) -> None:
    """Refuse a huge body before it is read. The file itself is checked again later."""
    length = request.headers.get("content-length", "")
    if not (length.isascii() and length.isdigit()):
        raise HTTPException(411, "The upload size is missing.")
    if int(length) > storage.MAX_PDF_BYTES + 64 * 1024:
        raise HTTPException(413, "The PDF must be 5 MB or smaller.")


def read_pdf(upload: object) -> tuple[bytes, str]:
    if not getattr(upload, "filename", ""):
        raise HTTPException(400, "Choose a PDF file.")
    data = upload.file.read(storage.MAX_PDF_BYTES + 1)
    if len(data) > storage.MAX_PDF_BYTES:
        raise HTTPException(413, "The PDF must be 5 MB or smaller.")
    # Look at the content. A file name or content type is easy to fake.
    if not data.startswith(b"%PDF-"):
        raise HTTPException(400, "That file is not a PDF.")
    name = "".join(c for c in upload.filename if c.isprintable())
    return data, name.replace("\\", "/").split("/")[-1][:200] or "document.pdf"


def extracted_values(found: dict) -> tuple[dict, list[dict], list[str]]:
    """Run the text from the PDF through the same parsers as typed input."""
    fields = {name: [row[name] for row in found["lines"]] for name in LINE_FIELDS}
    form = FormData(
        list(found["header"].items())
        + [(name, value) for name, values in fields.items() for value in values]
    )
    header, lines, errors, _, _ = read_form(form)
    return header, lines, found["warnings"] + errors


def upload_page(request, user, error=None, code=200):
    return page(request, "upload.html", status_code=code, user=user, error=error)


# These two must come before /pos/{po_id}, or "upload" would be read as an ID.
@router.get("/pos/upload")
def upload_form(request: Request, user: User = Depends(current_user)):
    require_creator(user)
    return upload_page(request, user)


@router.post("/pos/upload", dependencies=[Depends(limit_upload)])
def create_from_pdf(
    request: Request,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    require_creator(user)
    data, name = read_pdf(form.get("file"))
    found = read_pdf_text(data)
    if found is None:
        header, lines = {}, []
        source = {
            "extraction_method": "manual",
            "original_extraction": {"unreadable": True},
        }
    else:
        header, lines, warnings = extracted_values(found)
        source = {
            "extraction_method": "text_layer",
            # What the PDF said, kept even if the user later corrects the PO.
            "original_extraction": {**found, "warnings": warnings},
        }
    session.rollback()  # hold no database transaction while the upload runs
    key = f"uploads/{secrets.token_hex(16)}.pdf"
    storage.upload_pdf(key, data)
    source.update(file_key=key, file_name=name)
    try:
        po_id = workflow.create_po(session, user, header, lines, source)
    except HTTPException as exc:
        if exc.detail != workflow.DUPLICATE:
            raise
        message = f"{exc.detail} No new PO was created."
        return upload_page(request, user, message, 409)
    return RedirectResponse(f"/pos/{po_id}/edit", status_code=303)


@router.get("/pos/{po_id}")
def view_po(
    po_id: int,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    po = get_visible_po(session, user, po_id)
    lines = workflow.load_lines(session, po.id)
    history = session.execute(
        select(History, User.username)
        .join(User, User.id == History.actor_id)
        .where(History.po_id == po.id)
        .order_by(History.id)
    ).all()
    editable = is_owner(user, po) and po.status in workflow.EDITABLE
    # Buttons are only hidden here for tidiness. The POST routes enforce the rules.
    can_decide = (
        user.is_approver and po.status == "SUBMITTED" and po.creator_id != user.id
    )
    return page(
        request,
        "detail.html",
        user=user,
        po=po,
        lines=lines,
        history=history,
        creator=session.get(User, po.creator_id).username,
        calculated=line_total_calculated(lines),
        problems=submit_problems(po, lines),
        editable=editable,
        can_decide=can_decide,
    )


@router.get("/pos/{po_id}/edit")
def edit_page(
    po_id: int,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    po = get_visible_po(session, user, po_id)
    require_owner(user, po)
    if po.status not in workflow.EDITABLE:
        raise HTTPException(409, f"Not allowed while the PO is {po.status}.")
    saved = workflow.load_lines(session, po.id)
    typed = {
        "po_number": po.po_number or "",
        "po_date": po.po_date.strftime("%d-%m-%Y") if po.po_date else "",
        "vendor_name": po.vendor_name or "",
        "document_total": plain_amount(po.document_total_paise),
    }
    lines = [
        {
            "sku": line.sku or "",
            "description": line.description or "",
            "quantity": "" if line.quantity is None else f"{line.quantity.normalize():f}",
            "unit_price": plain_amount(line.unit_price_paise),
            "line_total": plain_amount(line.line_total_paise),
        }
        for line in saved
    ]
    found = po.original_extraction or {}
    notice = None
    if found.get("unreadable"):
        notice = (
            "This PDF can't be read automatically. "
            "Please type the details by hand."
        )
    elif po.extraction_method == "text_layer":
        notice = "These values were read from the PDF. Compare them with the original."
    # Highlights describe the saved values, using the same checks as submit.
    return show_form(
        request, user, f"/pos/{po.id}", typed, lines, po.version,
        problems=find_problems(po, saved), notes=found.get("warnings", []),
        notice=notice, po_id=po.id,
    )


@router.post("/pos/{po_id}")
def save_po(
    po_id: int,
    request: Request,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    # Permission is checked before the typed values are looked at.
    require_owner(user, get_visible_po(session, user, po_id))
    version = read_version(form)
    header, lines, errors, typed, typed_lines = read_form(form)
    if errors:
        return show_form(
            request, user, f"/pos/{po_id}", typed, typed_lines, version,
            error=" ".join(errors), code=400,
        )
    try:
        workflow.edit_po(session, user, po_id, version, header, lines)
    except HTTPException as exc:
        if exc.detail != workflow.DUPLICATE:
            raise
        return show_form(
            request, user, f"/pos/{po_id}", typed, typed_lines, version, code=409,
            problems=[(("po_number",), exc.detail)], po_id=po_id,
        )
    return RedirectResponse(f"/pos/{po_id}", status_code=303)


@router.post("/pos/{po_id}/file", dependencies=[Depends(limit_upload)])
def upload_file(
    po_id: int,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    version = read_version(form)
    po = get_visible_po(session, user, po_id)
    workflow.check_can_attach(user, po, version)
    data, name = read_pdf(form.get("file"))
    session.rollback()  # hold no database transaction while the upload runs
    # The storage name is random. Nothing the user typed is part of it.
    key = f"po-{po_id}/{secrets.token_hex(16)}.pdf"
    storage.upload_pdf(key, data)
    workflow.attach_file(session, user, po_id, version, key, name)
    return RedirectResponse(f"/pos/{po_id}", status_code=303)


@router.get("/pos/{po_id}/file")
def open_file(
    po_id: int,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    po = get_visible_po(session, user, po_id)  # 404 before any link is made
    if not po.file_key:
        raise HTTPException(404, "No PDF is attached to this PO.")
    return RedirectResponse(
        storage.signed_link(po.file_key),
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/pos/{po_id}/submit")
def submit(
    po_id: int,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    workflow.submit_po(session, user, po_id, read_version(form))
    return RedirectResponse(f"/pos/{po_id}", status_code=303)


@router.post("/pos/{po_id}/approve")
def approve(
    po_id: int,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    remark = clean(form.get("remark"))
    workflow.decide_po(session, user, po_id, read_version(form), True, remark)
    return RedirectResponse(f"/pos/{po_id}", status_code=303)


@router.post("/pos/{po_id}/reject")
def reject(
    po_id: int,
    user: User = Depends(csrf_user),
    form: FormData = Depends(form_data),
    session: Session = Depends(get_session),
):
    remark = clean(form.get("remark"))
    workflow.decide_po(session, user, po_id, read_version(form), False, remark)
    return RedirectResponse(f"/pos/{po_id}", status_code=303)
