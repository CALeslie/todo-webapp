"""Moderation: admins removing public pins, and the notices that tell the
pin's owner what happened.

When an admin deletes a public pin:
1. the to-do is deleted from the database,
2. its owner gets a Notice with the admin's reason (and a ban end date, if
   the admin chose a ban), shown as a popup the next time they open the site,
3. if there's a ban, the owner's other public pins are made private and they
   can't make pins public again until the ban ends. They can still use their
   own to-do list and map as normal.
"""

from datetime import timedelta

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select, update

from src.auth import AdminUser, CurrentUser
from src.database import SessionDep
from src.models import Notice, NoticePublic, PinRemoval, Todo, User, as_utc, utc_now

router = APIRouter()


@router.delete("/admin/pins/{todo_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["admin"])
def remove_public_pin(todo_id: int, payload: PinRemoval, session: SessionDep, admin: AdminUser):
    """Admins only: delete someone's public pin (the whole to-do), give a
    reason, and optionally ban the owner from public pins for `ban_days`.
    Only public pins can be removed this way (404 otherwise)."""
    todo = session.get(Todo, todo_id)
    if todo is None or not todo.is_public:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Public pin {todo_id} not found")
    owner = session.get(User, todo.user_id)

    ban_until = None
    if payload.ban_days is not None:
        ban_until = utc_now() + timedelta(days=payload.ban_days)
        # Never shorten a longer ban that's already running.
        if owner.public_ban_until is not None and as_utc(owner.public_ban_until) > ban_until:
            ban_until = as_utc(owner.public_ban_until)
        owner.public_ban_until = ban_until
        session.add(owner)
        # Take the rest of their public pins off everyone's map too.
        session.exec(update(Todo).where(Todo.user_id == owner.id).values(is_public=False))

    session.add(Notice(user_id=owner.id, pin_title=todo.title, reason=payload.reason, ban_until=ban_until))
    session.delete(todo)
    session.commit()


@router.get("/notices", response_model=list[NoticePublic], tags=["notices"])
def list_notices(session: SessionDep, user: CurrentUser):
    """Your notices that you haven't dismissed yet, oldest first."""
    return session.exec(
        select(Notice).where(Notice.user_id == user.id, Notice.seen == False)  # noqa: E712
        .order_by(Notice.id)
    ).all()


@router.post("/notices/{notice_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT, tags=["notices"])
def dismiss_notice(notice_id: int, session: SessionDep, user: CurrentUser):
    """Mark one of your notices as seen, so it doesn't pop up again."""
    notice = session.get(Notice, notice_id)
    if notice is None or notice.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Notice {notice_id} not found")
    notice.seen = True
    session.add(notice)
    session.commit()
