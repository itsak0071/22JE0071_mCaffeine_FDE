"""Access control: who may see a purchase order and who may act on it.

401 = not logged in.
403 = logged in and allowed to know about it, but not allowed to do this.
404 = the PO does not exist OR you may not see it (so IDs reveal nothing).
"""

from fastapi import Depends, HTTPException, Request
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import PurchaseOrder, User
from app.security import tokens_match


def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    """Reload the user from the database on every request."""
    user_id = request.session.get("user_id")
    user = session.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(401, "Please log in.")
    return user


async def check_csrf(request: Request) -> None:
    """The token in the form (or header) must match the one in the signed cookie."""
    received = request.headers.get("x-csrf-token")
    if received is None:
        received = (await request.form()).get("csrf_token")
    if not tokens_match(request.session.get("csrf_token"), received):
        raise HTTPException(403, "Missing or invalid CSRF token. Reload and retry.")


async def csrf_user(request: Request, user: User = Depends(current_user)) -> User:
    """For every logged-in POST: first the login check, then the CSRF check."""
    await check_csrf(request)
    return user


def require_creator(user: User) -> None:
    if not user.is_creator:
        raise HTTPException(403, "Only a creator can do this.")


def require_approver(user: User) -> None:
    if not user.is_approver:
        raise HTTPException(403, "Only an approver can do this.")


def visible_pos_query(user: User):
    """Creators see their own POs. Approvers also see every PO that is not a draft."""
    rules = [false()]
    if user.is_creator:
        rules.append(PurchaseOrder.creator_id == user.id)
    if user.is_approver:
        rules.append(PurchaseOrder.status != "DRAFT")
    return select(PurchaseOrder).where(or_(*rules))


def get_visible_po(
    session: Session, user: User, po_id: int, lock: bool = False
) -> PurchaseOrder:
    """The only way a route loads one PO. lock=True holds the row until commit."""
    po = None
    if 0 < po_id < 2**31:
        query = visible_pos_query(user).where(PurchaseOrder.id == po_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        po = session.scalar(query)
    if po is None:
        raise HTTPException(404, "Purchase order not found.")
    return po


def is_owner(user: User, po: PurchaseOrder) -> bool:
    return user.is_creator and po.creator_id == user.id


def require_owner(user: User, po: PurchaseOrder) -> None:
    if not is_owner(user, po):
        raise HTTPException(403, "Only the creator of this PO can change or submit it.")


def forbid_self_decision(user: User, po: PurchaseOrder) -> None:
    if po.creator_id == user.id:
        raise HTTPException(403, "You cannot approve or reject your own PO.")
