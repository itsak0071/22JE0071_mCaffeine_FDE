"""Saving and moving a PO: DRAFT -> SUBMITTED -> APPROVED, or REJECTED -> SUBMITTED.

Who may act is decided in app/access.py. This file decides what is a valid move.
Each change and its history row are committed together, or not at all.
"""

import logging

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.access import (
    forbid_self_decision,
    get_visible_po,
    require_approver,
    require_creator,
    require_owner,
)
from app.models import History, LineItem, PurchaseOrder, User
from app.services.checks import submit_problems

logger = logging.getLogger("app.workflow")
EDITABLE = ("DRAFT", "REJECTED")
DUPLICATE = "This PO number already exists."
HEADER = ("po_number", "po_date", "vendor_name", "document_total_paise")


def load_lines(session: Session, po_id: int) -> list[LineItem]:
    query = select(LineItem).where(LineItem.po_id == po_id)
    return list(session.scalars(query.order_by(LineItem.position)))


def _require_state(po: PurchaseOrder, allowed: tuple, version: int) -> None:
    if po.status not in allowed:
        raise HTTPException(409, f"Not allowed while the PO is {po.status}.")
    if po.version != version:
        raise HTTPException(409, "This PO changed since you opened it. Reload it.")


def _flush_unique(session: Session) -> None:
    """The database constraint rejects duplicates, even from two requests at once."""
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if exc.orig.diag.constraint_name == "purchase_orders_po_number_key":
            # Deliberately says nothing about whose PO has this number.
            raise HTTPException(409, DUPLICATE) from None
        raise


def _add_lines(session: Session, po_id: int, lines: list[dict]) -> None:
    for position, values in enumerate(lines, start=1):
        session.add(LineItem(po_id=po_id, position=position, **values))


def create_po(
    session: Session,
    user: User,
    header: dict,
    lines: list[dict],
    source: dict | None = None,
) -> int:
    """source holds what an upload adds: the file and how the values were read."""
    require_creator(user)
    po = PurchaseOrder(creator_id=user.id, status="DRAFT", **header, **(source or {}))
    session.add(po)
    _flush_unique(session)
    _add_lines(session, po.id, lines)
    session.commit()
    logger.info("PO %s created by user %s", po.id, user.id)
    return po.id


def check_can_attach(user: User, po: PurchaseOrder, version: int) -> None:
    require_owner(user, po)
    _require_state(po, EDITABLE, version)


def attach_file(
    session: Session, user: User, po_id: int, version: int, key: str, name: str
) -> None:
    # Checked again with the row locked: the PO may have moved during the upload.
    po = get_visible_po(session, user, po_id, lock=True)
    check_can_attach(user, po, version)
    po.file_key, po.file_name = key, name
    po.version += 1
    session.commit()
    logger.info("PDF attached to PO %s by user %s", po_id, user.id)


def edit_po(
    session: Session,
    user: User,
    po_id: int,
    version: int,
    header: dict,
    lines: list[dict],
) -> None:
    po = get_visible_po(session, user, po_id, lock=True)
    require_owner(user, po)
    _require_state(po, EDITABLE, version)
    if po.status == "REJECTED" and any(header[name] is None for name in HEADER):
        raise HTTPException(400, "A rejected PO must keep all four header fields.")
    for name, value in header.items():
        setattr(po, name, value)
    po.version += 1
    _flush_unique(session)
    session.execute(delete(LineItem).where(LineItem.po_id == po.id))
    _add_lines(session, po.id, lines)
    session.commit()
    logger.info("PO %s edited by user %s", po_id, user.id)


def _move(
    session: Session,
    user: User,
    po: PurchaseOrder,
    new_status: str,
    action: str,
    remark: str | None,
) -> None:
    po_id, old_status, version = po.id, po.status, po.version
    # The WHERE clause makes this atomic: only one competing request can match.
    result = session.execute(
        update(PurchaseOrder)
        .where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.status == old_status,
            PurchaseOrder.version == version,
        )
        .values(status=new_status, version=version + 1)
    )
    if result.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "This PO changed since you opened it. Reload it.")
    session.add(History(po_id=po_id, actor_id=user.id, action=action, remark=remark))
    session.commit()
    logger.info("PO %s %s by user %s", po_id, action, user.id)


def submit_po(session: Session, user: User, po_id: int, version: int) -> None:
    po = get_visible_po(session, user, po_id, lock=True)
    require_owner(user, po)
    _require_state(po, EDITABLE, version)
    problems = submit_problems(po, load_lines(session, po.id))
    if problems:
        raise HTTPException(400, "Cannot submit. " + " ".join(problems))
    action = "RESUBMIT" if po.status == "REJECTED" else "SUBMIT"
    _move(session, user, po, "SUBMITTED", action, None)


def decide_po(
    session: Session,
    user: User,
    po_id: int,
    version: int,
    approve: bool,
    remark: str,
) -> None:
    # Order: role, then visibility, then "not your own", then state, then reason.
    require_approver(user)
    po = get_visible_po(session, user, po_id)
    forbid_self_decision(user, po)
    _require_state(po, ("SUBMITTED",), version)
    remark = remark.strip()
    if not approve and not remark:
        raise HTTPException(400, "A rejection reason is required.")
    new_status, action = ("APPROVED", "APPROVE") if approve else ("REJECTED", "REJECT")
    _move(session, user, po, new_status, action, remark or None)
